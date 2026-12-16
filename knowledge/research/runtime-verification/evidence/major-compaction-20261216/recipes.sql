-- GoogleSQL templates. Run only on disposable databases. The note specifies
-- when to run each statement and how to capture server commit timestamps.
-- Repeat the first DDL with DirectT and ReplayT, renaming both indexes.
-- Use the default 1h retention in A. After the initial history sample run
-- ALTER DATABASE <B> SET OPTIONS (version_retention_period='2h') in B.
-- For RebuiltT, create both indexes only after the updates.
CREATE TABLE HistoryT (
  Id INT64 NOT NULL, A INT64, B INT64, V INT64, Pad STRING(512)
) PRIMARY KEY (Id);
CREATE INDEX HistoryTByA ON HistoryT(A);
CREATE INDEX HistoryTByB ON HistoryT(B);

-- After seeding, pin this ANALYZE package and version 9 in QueryOptions.
ANALYZE;
SELECT PACKAGE_NAME, ALLOW_GC FROM INFORMATION_SCHEMA.SPANNER_STATISTICS;
-- Replace the placeholder with the new analyze_* identifier.
ALTER STATISTICS <package> SET OPTIONS (allow_gc=false);

-- Also run with literal 0 for @lo. Repeat on all three controls.
@{AUTO_PARAMETER='OFF'} SELECT COUNT(*) FROM HistoryT@{FORCE_INDEX=HistoryTByA} WHERE A=0 AND Id>=@lo;
@{AUTO_PARAMETER='OFF'} SELECT COUNT(*) FROM HistoryT@{FORCE_INDEX=HistoryTByB} WHERE B=2 AND Id>=@lo;
@{AUTO_PARAMETER='OFF'} SELECT COUNT(*) FROM HistoryT@{FORCE_INDEX=HistoryTByA} WHERE A>=0 AND Id>=@lo;
@{AUTO_PARAMETER='OFF'} SELECT Id FROM HistoryT WHERE (A=0 OR B=2) AND Id>=@lo ORDER BY Id LIMIT 10;

-- Use exact read_timestamp and return_read_timestamp on both paths.
SELECT COUNT(*) FROM HistoryT@{FORCE_INDEX=_BASE_TABLE} WHERE A=0;
SELECT COUNT(*) FROM HistoryT@{FORCE_INDEX=HistoryTByA} WHERE A=0;

-- Repeat the reads after the returned operation completes without error.
CALL compact_all();

CREATE TABLE U (
  Id INT64 NOT NULL,
  CommitTs TIMESTAMP NOT NULL OPTIONS (allow_commit_timestamp=true),
  Payload BYTES(512) NOT NULL
) PRIMARY KEY (Id);
SELECT SPLIT_KEY FROM SPANNER_SYS.USER_SPLIT_POINTS ORDER BY SPLIT_KEY;
SELECT COUNT(*) FROM U;
-- One of the six interventions. Use the commit response for T.
UPDATE U SET Payload=Payload WHERE Id=8462;
-- For each boundary k, compare the two-key ranges [k-2,k-1], [k-1,k], [k,k+1].
-- Read Scan.executionStats.execution_summary.num_executions on each.
SELECT COUNT(*) FROM U WHERE Id BETWEEN 4223 AND 4224;
-- Range j starts at 4224*j and ends at 4224*j+4223. Bind @x as TIMESTAMP.
-- Run each projection with TRUE and FALSE and both > and >=.
@{ALLOW_TIMESTAMP_PREDICATE_PUSHDOWN=TRUE}
SELECT COUNT(*) FROM U WHERE Id BETWEEN 0 AND 4223 AND CommitTs > @x;
@{ALLOW_TIMESTAMP_PREDICATE_PUSHDOWN=TRUE}
SELECT COUNT(*),COALESCE(SUM(BYTE_LENGTH(Payload)),0)
FROM U WHERE Id BETWEEN 0 AND 4223 AND CommitTs >= @x;


-- Fresh control. Create four tables with the U schema and no split points.
-- ChangeP, SameP, SelfP, PlainP each have IDs 0..4223. No delete or clear.
UPDATE SelfP SET Payload=Payload WHERE Id=14;
-- Use the same predicates and projections as for U, with fresh table names.
-- Nanosecond follow-up after compaction. For ChangeP set T to the later
-- payload-only write time. For PlainP set T to the maximum visible timestamp.
-- Bind x=T+d ns with d in [-1000,-999,-501,-500,-499,-1,0,1,499,500,501,999,1000].
-- Encode as a TIMESTAMP parameter with up to nine digits after the decimal.
SELECT MAX(CommitTs) FROM PlainP;
SELECT @x AS probe;
@{ALLOW_TIMESTAMP_PREDICATE_PUSHDOWN=TRUE}
SELECT COUNT(*),COALESCE(SUM(BYTE_LENGTH(Payload)),0)
FROM ChangeP WHERE Id BETWEEN 0 AND 4223 AND CommitTs > @x;

-- Clustered and striped reloads use U in sequence. Bind the final commit
-- for zero hits and the previous commit for 1,024 hits. Also run >= at the
-- final timestamp, < at the first, and a one-second interval ending there.
@{ALLOW_TIMESTAMP_PREDICATE_PUSHDOWN=TRUE}
SELECT COUNT(*),COALESCE(SUM(BYTE_LENGTH(Payload)),0) FROM U WHERE CommitTs > @x;
-- For the four-touch series, add AND Id BETWEEN 4224*j AND 4224*j+4223
-- using each literal pair of endpoints for j=0..7 and the zero-hit timestamp.

-- Other controls, each with its own physical table.
CREATE TABLE SouthMap (Id INT64 NOT NULL,G INT64 NOT NULL) PRIMARY KEY(Id);
CREATE TABLE SouthRows (Pid INT64 NOT NULL,N INT64 NOT NULL,Cost INT64 NOT NULL) PRIMARY KEY(Pid,N);
INSERT INTO SouthMap (Id,G) SELECT i,MOD(i,25) FROM UNNEST(GENERATE_ARRAY(0,799)) i;
INSERT INTO SouthRows (Pid,N,Cost) SELECT DIV(i,17),MOD(i,17),i*7 FROM UNNEST(GENERATE_ARRAY(0,13599)) i;
-- val=0. TRUE uses k=1..32,64,128,256. FALSE uses 1,7,19,20,21,32.
@{AUTO_PARAMETER='OFF',FORCE_JOIN_ORDER=TRUE}
SELECT c.Pid,c.N FROM SouthRows c JOIN@{JOIN_METHOD=APPLY_JOIN,BATCH_MODE=TRUE} SouthMap p
ON c.Pid=p.Id WHERE p.G=@val ORDER BY c.Pid,c.N LIMIT @k;

CREATE TABLE Triple (A INT64 NOT NULL,Pos INT64 NOT NULL,M INT64 NOT NULL) PRIMARY KEY(A,Pos,M);
-- Seed (2,10..330 by tens,5) and (2,90 or 190,50..249).
-- Split at all three keys (2,35,m) for m=3,5,7. pos=[20,30,35,40,50,280,290,300,310].
-- Sizes 2 and 3. With no M predicate, 3 returned INVALID_ARGUMENT.
-- Also try M=5, M=4, M BETWEEN 4 AND 6, M BETWEEN 1 AND 9.
SELECT Pos FROM Triple@{FORCE_INDEX=_BASE_TABLE,SEEKABLE_KEY_SIZE=2}
WHERE A=2 AND Pos IN UNNEST(@pos) ORDER BY Pos;
-- Sizes 0,1,2. Also try IN UNNEST of the 12 matching positions and IF(expr,TRUE,FALSE) for 0,1.
SELECT COUNT(*) FROM Triple@{FORCE_INDEX=_BASE_TABLE,SEEKABLE_KEY_SIZE=0}
WHERE A=2 AND (Pos BETWEEN 20 AND 50 OR Pos BETWEEN 120 AND 150 OR Pos BETWEEN 220 AND 250);

CREATE TABLE F(Id INT64 NOT NULL,V INT64 NOT NULL) PRIMARY KEY(Id);
-- IDs 0..2531, V=1. Boundaries 0,257,531,822,1130,1455,1797,2156,2532.
-- Managed had only the first three internal boundaries. Omni had all seven.
-- Use boundary offsets [0,8),[0,1),[0,2),[1,4),[1,8),[6,8),[1,6).
-- Default and explicit SCAN_METHOD=ROW or BATCH.
SELECT SUM(V) FROM F WHERE Id>=0 AND Id<2532;

-- Two-hour retention test on the four fresh tables. Use single-use read-only
-- transactions with read_timestamp set to the final seed commit or to the
-- payload update commit and return_read_timestamp=true. Repeat as a current read.
SELECT CommitTs, Payload FROM ChangeP WHERE Id=14;
-- Match the bytes to the deterministic payload for seed 14 or 33806.
-- Check each table's maximum visible timestamp and echo the parameter.
SELECT MAX(CommitTs) FROM ChangeP;
SELECT @x AS probe;
-- Repeat with COUNT(*) alone and with the sum. Both > and >=, both hint
-- settings, and offsets -1000,-1,0,1,1000 ns on the four tables.
@{ALLOW_TIMESTAMP_PREDICATE_PUSHDOWN=TRUE}
SELECT COUNT(*),COALESCE(SUM(BYTE_LENGTH(Payload)),0) FROM ChangeP
WHERE Id BETWEEN 0 AND 4223 AND CommitTs > @x;


-- Repeat U's DDL as BeforeCuts and AfterCuts, initially empty on Omni.
-- Add integer split points at 1000,2000,3000,4000,5000 to BeforeCuts.
-- Add only 1000,2000 to AfterCuts. Verify six and three Scan executions.
-- Seed both tables together. Commit IDs 0..5999 in ascending groups of 1000
-- with the payload recipe for U. The last two commits supply hits and initial.
-- Update Payload in both tables in one commit per ID. ID 2011 uses seed 8200
-- (prior). Now add the other three AfterCuts points and verify six executions.
-- Update 3011 using seed 8303 (late), then 11 using seed 8305 (latest).
-- ANALYZE and pin. For @x use each of the five recorded commit timestamps.
-- Compare TRUE, FALSE and omitted. Also test TRUE on each 1000-key interval
-- by adding AND Id>=1000*j AND Id<1000*(j+1) for literal j=0..5.
-- Repeat after compact_all completes. Run against both tables throughout.
@{ALLOW_TIMESTAMP_PREDICATE_PUSHDOWN=TRUE}
SELECT COUNT(*),SUM(BYTE_LENGTH(Payload)) FROM BeforeCuts WHERE CommitTs>@x;

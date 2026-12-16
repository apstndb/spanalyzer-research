-- GoogleSQL templates, not a single SQL script. Use a new disposable local
-- single-server Omni container for each experiment and build in runs.csv.
-- Use the pinned image ID, start-single-server and a loopback port.
-- All times in the CSVs are UTC. Rebind relative to your own commit times.
-- Use multiplexed sessions. After seeding, compare these catalog rows before
-- and after each ANALYZE. Select only the newly created analyze_* package.
SELECT package_name,allow_gc FROM information_schema.spanner_statistics ORDER BY package_name;
ANALYZE;
-- Substitute its identifier in ALTER STATISTICS <name> SET OPTIONS (allow_gc=false).
-- For each measured ExecuteSql set query_mode PROFILE and QueryOptions
-- optimizer_version "9", optimizer_statistics_package <name>. Check the
-- effective version and package in query_stats. Current reads are strong.
-- Use read_timestamp with return_read_timestamp=true for historical reads.
-- At each compaction point wait for the returned operation to complete successfully.
CALL compact_all();

-- Q7. One table per name. Use INSERT DML for 800 parents, then 13,600 children
-- in SouthRows, then Narrow and Wide. Insert each padded table 800 rows per
-- transaction with the same child expressions and REPEAT('x',8) or 1024.
CREATE TABLE SouthMap (Id INT64 NOT NULL,G INT64 NOT NULL) PRIMARY KEY(Id);
CREATE TABLE SouthRows (Pid INT64 NOT NULL,N INT64 NOT NULL,Cost INT64 NOT NULL) PRIMARY KEY(Pid,N);
CREATE TABLE Narrow (Pid INT64 NOT NULL,N INT64 NOT NULL,Cost INT64 NOT NULL,Pad STRING(2048) NOT NULL) PRIMARY KEY(Pid,N);
CREATE TABLE Wide (Pid INT64 NOT NULL,N INT64 NOT NULL,Cost INT64 NOT NULL,Pad STRING(2048) NOT NULL) PRIMARY KEY(Pid,N);
INSERT INTO SouthMap (Id,G) SELECT i,MOD(i,25) FROM UNNEST(GENERATE_ARRAY(0,799)) i;
INSERT INTO SouthRows (Pid,N,Cost) SELECT DIV(i,17),MOD(i,17),i*7 FROM UNNEST(GENERATE_ARRAY(0,13599)) i;
-- Bind val and k as INT64. Use 0 for hits or 25 for misses, k = 1, 4 or 16.
-- Also test c.Cost, Wide with IDs alone and Wide with c.Pad. Change BATCH_MODE
-- to FALSE for the SouthRows ID control at k=16. Read the child Scan total
-- and Distributed Cross Apply's Number of Batches separately.
@{AUTO_PARAMETER='OFF',FORCE_JOIN_ORDER=TRUE} SELECT c.Pid,c.N FROM SouthRows c JOIN@{JOIN_METHOD=APPLY_JOIN,BATCH_MODE=TRUE} SouthMap p ON c.Pid=p.Id WHERE p.G=@val ORDER BY c.Pid,c.N LIMIT @k;
@{AUTO_PARAMETER='OFF',FORCE_JOIN_ORDER=TRUE} SELECT c.Pid,c.N,c.Pad FROM Wide c JOIN@{JOIN_METHOD=APPLY_JOIN,BATCH_MODE=TRUE} SouthMap p ON c.Pid=p.Id WHERE p.G=@val ORDER BY c.Pid,c.N LIMIT @k;

-- prime7 starts with three packages. Repeat with the same data after five
-- restarts of this container, keeping the packages. See batch-order.csv for
-- the order. refresh7 also starts with three packages. Read, pause 48 s, read,
-- restart and read. Add P4 and then P5, reading after each. Pause 48 s, read,
-- restart and read. Add P6, read, restart and read. For age7 use P1 and one of
-- P2/P3. Leave the other unused for 121 s. Test all three, add an unrelated
-- table AsideT(Id INT64 NOT NULL) PRIMARY KEY(Id) and repeat. Add P4. Compare
-- again before and after restart, after another 121 s, after adding column V
-- INT64 to AsideT and on another restart. Each phase uses two sessions.
-- text7. The comment form appends " /* control */" and spaced doubles the
-- spaces around FROM. Start with four packages. Use the target on P1, wide
-- projection on P2 and SELECT COUNT(*) FROM SouthMap on P3. Leave P4 idle.
-- After 121 s, test all four packages from each of two sessions. Add an
-- unrelated table ExtraT(Id INT64 NOT NULL) PRIMARY KEY(Id) and repeat.
-- arm7. Create the eight packages in the order below on LTS and in reverse
-- on r6.1. Make the early read as soon as each package is pinned.
-- target, count, filter, sum, child, single (BATCH_MODE=FALSE), wide, idle.
-- After 121 seconds issue the unchanged target in package order, then in
-- reverse on another session. The additional early controls follow.
SELECT COUNT(*) FROM SouthMap;
SELECT COUNT(*) FROM SouthMap WHERE G=@val;
SELECT SUM(G) FROM SouthMap;
SELECT SUM(Cost) FROM SouthRows WHERE Pid=@val;
@{AUTO_PARAMETER='OFF',FORCE_JOIN_ORDER=TRUE} SELECT c.Pid,c.N FROM SouthRows c JOIN@{JOIN_METHOD=APPLY_JOIN,BATCH_MODE=FALSE} SouthMap p ON c.Pid=p.Id WHERE p.G=@val ORDER BY c.Pid,c.N LIMIT @k;

-- pred7 repeats the arm7 schedule with a new database. In creation order
-- on LTS, use the above G=@val count with 0, 1 and 25 for filter, other and
-- miss. Then run the next six queries as literal, range, modulo, prefix,
-- lookup and compute. Set val to 1, 0, 32, 0 and 0 in the five parameterized
-- queries. Leave the last package idle. Reverse the creation order on r6.1.
-- In both runs bind val=0 and k=16 on the later SouthRows join.
SELECT COUNT(*) FROM SouthMap WHERE G=0;
SELECT COUNT(*) FROM SouthMap WHERE G<@val;
SELECT COUNT(*) FROM SouthMap WHERE MOD(Id,25)=@val;
SELECT COUNT(*) FROM SouthMap WHERE Id<@val;
SELECT COUNT(*) FROM SouthMap WHERE Id=@val;
SELECT SUM(IF(G=@val,1,0)) FROM SouthMap;

-- Q9. No split point or key condition. Check two consecutive unfiltered
-- COUNT(*) profiles for one Scan execution and the expected row count.
-- Use Mutation API writes. Payload(i) is Python Random(i).randbytes(128).
-- A pending value means spanner.commit_timestamp(). Bind x as TIMESTAMP.
CREATE TABLE LagMiddle(Id INT64 NOT NULL,CommitTs TIMESTAMP NOT NULL OPTIONS (allow_commit_timestamp=true),Payload BYTES(4096) NOT NULL) PRIMARY KEY(Id);
-- one9. Insert 0..8191 into UniformT with pending timestamps in one commit S.
-- In each wave j=0..7 insert 1,024 rows per participating table in one commit Wj.
-- OrderedT uses block j, ReverseT block 7-j, StripedT uses Id % 8 = j.
-- Each block is 1,024 consecutive IDs. Store literal S except for RealEdge
-- and RealStripe which always use pending. Edge means ordered. Stripe means
-- striped. LagMiddle uses block (j+5)%8. Omit wave 7 for LagEdge, LagStripe,
-- LagMiddle, NewEdge and NewStripe. Analyze and compact. Fill all five in
-- a single commit L with S on Lag and pending on New. Compact again.
-- Update Payload only, same bytes for key 37, then new bytes for key 8154
-- using seed 8154+8192. Compact twice. Profile both sides of each intervention.
-- Check SELECT @x with each bound before profiling. For the last commit
-- bind its timestamp minus 1 ns (below), the timestamp itself (edge)
-- and the same value with >= (incl). Use strict > for below and edge.
-- For the tables below repeat with FALSE. The bytes variant in one9 adds
-- COALESCE(SUM(Id),0) before the payload sum. Also test >= at equal bounds.
@{ALLOW_TIMESTAMP_PREDICATE_PUSHDOWN=TRUE} SELECT COUNT(*) FROM LagMiddle WHERE CommitTs > @x;
-- band9. Use fresh tables with the same schema. Seed Paint at S, then the
-- other tables with literal S. Leave 8*i+3 absent on Append tables only.
-- Analyze, compact and capture the strong read timestamp base. Add or update
-- the first 1, 16, 240 and 767 remaining keys from that sequence per commit.
-- AppendBack stores S, AppendReal uses pending. Paint writes only new bytes.
-- Restamp and PendingTs write only CommitTs (S and pending respectively).
-- BothCols updates both with S. ReplaceT uses replace with S. New bytes
-- for existing rows use seed Id+8192. Compact twice after wave 4.
@{ALLOW_TIMESTAMP_PREDICATE_PUSHDOWN=TRUE} SELECT COUNT(*) FROM AppendReal WHERE CommitTs > @x;
@{ALLOW_TIMESTAMP_PREDICATE_PUSHDOWN=TRUE} SELECT COUNT(*),COALESCE(SUM(BYTE_LENGTH(Payload)),0) FROM Paint WHERE CommitTs > @x;

-- touch9 and differ9. Seed 4,096 keys per table with 17 copies of byte 'a'
-- per payload and a shared S. In touch9 insert all at once. In differ9 commit
-- 0..2047 at S and the rest with literal S. Analyze, compact, record base.
-- Update X for 0..99 to 18 bytes. Update Y for 100 keys to 19 bytes.
-- touch9 starts Y at 50 and repeats X with 20 bytes. KeepStamp never writes
-- CommitTs again. WriteStamp writes S on every update. In differ9 use
-- starts 0, 50, 100 or 3900 and the combinations described in the note.
-- Test COUNT alone and with Id, X, Y, X+Y or Z aggregates. Compare base
-- and the individual commit times. Historical controls read at base with x=S.
CREATE TABLE KeepStamp(Id INT64 NOT NULL, CommitTs TIMESTAMP NOT NULL OPTIONS(allow_commit_timestamp=true), X BYTES(256) NOT NULL,Y BYTES(256) NOT NULL,Z BYTES(256) NOT NULL) PRIMARY KEY(Id);
@{ALLOW_TIMESTAMP_PREDICATE_PUSHDOWN=TRUE} SELECT COUNT(*),COALESCE(SUM(BYTE_LENGTH(X)),0),COALESCE(SUM(BYTE_LENGTH(Y)),0) FROM KeepStamp WHERE CommitTs > @x;

-- Q16. Mutation API, 20,000 IDs from zero, 2,000 per commit. V=3*Id and
-- Pad=REPEAT('x',512). O sets both A and B to Id%4, D to (Id+1)%4.
-- F sets A=Id%1000 and B=(7*Id+3)%1000. Train once on F, then recreate
-- all three objects before each independent load in this local database.
-- Insert first state, update only A and B for each remaining state.
-- In load-windows.csv, original_snapshot and last_commit are server times.
-- The client logs commit_logged after the final Commit returns, and
-- first_profile, pre_profile and post_profile after the corresponding RPCs.
-- In ind16 allow at least six seconds from the final Commit response
-- before the pre-compaction control. Do not subtract the two clocks.
-- Compare lo=0 (INT64) with literal 0. At each stage also run the two
-- literal equalities and the A equality on _BASE_TABLE at the original timestamp.
CREATE TABLE HistoryT(Id INT64 NOT NULL, A INT64,B INT64,V INT64,Pad STRING(512)) PRIMARY KEY(Id);
CREATE INDEX HistoryTByA ON HistoryT(A);
CREATE INDEX HistoryTByB ON HistoryT(B);
@{AUTO_PARAMETER='OFF'} SELECT COUNT(*) FROM HistoryT@{FORCE_INDEX=HistoryTByA} WHERE A=0 AND Id>=@lo;
@{AUTO_PARAMETER='OFF'} SELECT COUNT(*) FROM HistoryT@{FORCE_INDEX=HistoryTByB} WHERE B=2 AND Id>=@lo;
@{AUTO_PARAMETER='OFF'} SELECT COUNT(*) FROM HistoryT@{FORCE_INDEX=HistoryTByA} WHERE A>=0 AND Id>=@lo;
@{AUTO_PARAMETER='OFF'} SELECT Id FROM HistoryT WHERE (A=0 OR B=2) AND Id>=@lo ORDER BY Id LIMIT 10;

-- Q17. IDs 0..7999, C=Id%1000, V=Random(Id).randbytes(width) in Python.
-- Seed via Mutation API, 128 keys per table per commit. Analyze then use
-- AddSplitPoints with 999,2000,2999,4000,4999,6000,6999. EvenT uses the
-- multiples of 1000 instead. UncutT has no points. Check USER_SPLIT_POINTS,
-- repeated full counts and the three two-key windows below. Expect 1,2,1
-- executions at (lo,hi)=(p-2,p-1),(p-1,p),(p,p+1) as integer literals.
CREATE TABLE WidePastThin(Id INT64 NOT NULL,C INT64 NOT NULL,V BYTES(4096) NOT NULL) PRIMARY KEY(Id);
SELECT SPLIT_KEY FROM SPANNER_SYS.USER_SPLIT_POINTS ORDER BY SPLIT_KEY;
SELECT COUNT(*) FROM WidePastThin WHERE Id BETWEEN 998 AND 999;
-- Compact, capture a strong read timestamp, then update V in the same chunks.
-- Capture a timestamp after every wave. Compare all exact timestamps and
-- strong reads before and after each subsequent compaction, then compact again.
-- Measure SUM(Id) alone and with the length projection. Repeat in reverse order.
-- Force SCAN_METHOD=ROW and BATCH with the length projection and in snap17
-- also with the ID projection. Inspect Scan.executionStats.scanned_rows.
SELECT SUM(Id) FROM WidePastThin;
SELECT SUM(Id),SUM(BYTE_LENGTH(V)),MIN(BYTE_LENGTH(V)),MAX(BYTE_LENGTH(V)) FROM WidePastThin;
SELECT SUM(Id),SUM(BYTE_LENGTH(V)),MIN(BYTE_LENGTH(V)),MAX(BYTE_LENGTH(V)) FROM WidePastThin@{SCAN_METHOD=ROW};
-- triple17. Cross all N=64 and W=512 triples, one full rewrite per step.
-- NovelT uses 64 each time and seed Id+8000*j on wave j=0,1,2.
-- hold17. Start at W then N. On the next wave leave untouched, repeat V,
-- use seed Id+8000 for V or change only C to (Id+1)%1000. Include N-only
-- sequences with and without another rewrite of V.
-- spot17. Start at W then N. In one commit change C to (Id+1)%1000 on
-- the first k keys in [999,2999,4999,6999], k=0..4. Separate controls
-- use [1499], [1999], [0,2000,4000,6000], or all keys 999..1999.
-- Confirm the exact edited key lists and lengths at each read timestamp.

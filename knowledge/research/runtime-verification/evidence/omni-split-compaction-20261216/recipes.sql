-- Omni GoogleSQL reproduction templates. Use separate disposable databases
-- for each series below. The workload profiles use optimizer version 9
-- and an explicitly named statistics package supplied in query options.
-- Run ANALYZE only where the instructions below specify it. Select the new
-- analyze_* package by comparing the catalog before and after.
ANALYZE;
SELECT PACKAGE_NAME, ALLOW_GC FROM INFORMATION_SCHEMA.SPANNER_STATISTICS;
ALTER STATISTICS <package> SET OPTIONS (allow_gc=false);
-- Wait for the returned operation via GetOperation before each post-call
-- measurement. Require done, CompactDatabaseMetadata and no error.
CALL compact_all();
SELECT @x AS probe;
SELECT SPLIT_KEY FROM SPANNER_SYS.USER_SPLIT_POINTS ORDER BY SPLIT_KEY;

-- Omni only. In one new single-server database use four copies of this
-- table, named WholeT, EarlyT, LateT and DenseT. Set optimizer version 9.
CREATE TABLE WholeT (
  Id INT64 NOT NULL,
  CommitTs TIMESTAMP NOT NULL OPTIONS (allow_commit_timestamp=true),
  Payload BYTES(4096) NOT NULL
) PRIMARY KEY (Id);

-- N=33792. Use DatabaseAdmin.AddSplitPoints, table field, one Key with
-- one INT64 part per point, expires in 2 h, at most eight points per RPC.
-- On EarlyT place every internal multiple of 4224. On DenseT use 1056.
-- Verify 1/8/1/32 executions for SELECT COUNT(*) in the table order above.
-- Insert Id=0..33791 in ascending groups of 128 via mutations. Commit
-- the same group to all four tables in one transaction. CommitTs uses
-- spanner.commit_timestamp(). Use Python random.Random(Id).randbytes(width)
-- for Payload. Run forward with width 64, 512, 4096. Run reverse with 512.
-- Each width and update order gets its own new database.
-- Run ANALYZE, pin the new package as above, then wait for compact_all().
-- S is the last seed commit. With updates to (Id,Payload) only, change Id=14
-- at T1, add the seven EarlyT points to LateT and verify its eight executions,
-- then change Id=33777 at T2. Use seed Id+33792 and all tables per commit.
-- Reverse trials swap those two Ids. Validate stored Payload after each write.
-- Repeat all profiles before the next manual compaction, after it and
-- after a second one. Wait for each operation to finish without errors.
-- Each stage requires 1/8/8/32 full executions twice. For each internal
-- boundary k the two-key probes from k-2, k-1 and k must have 1/2/1.
SELECT COUNT(*) FROM EarlyT WHERE Id BETWEEN 4223 AND 4224;
-- Eight predicates in CSV order, all TIMESTAMP parameters. Echo each value.
-- >= S, > S, >= T1, > T1, > T2-1us, >= T2, > T2, >= T2+1us.
-- Repeat on all four tables for TRUE and FALSE, count alone and with sum.
@{ALLOW_TIMESTAMP_PREDICATE_PUSHDOWN=TRUE}
SELECT COUNT(*),COALESCE(SUM(BYTE_LENGTH(Payload)),0)
FROM WholeT WHERE CommitTs > @x;
-- Both post-compaction stages, for > S and > T1. Substitute the literal
-- interval [1056*j,1056*(j+1)) for every j=0..31 in every table.
@{ALLOW_TIMESTAMP_PREDICATE_PUSHDOWN=TRUE}
SELECT COUNT(*),COALESCE(SUM(BYTE_LENGTH(Payload)),0)
FROM WholeT WHERE Id>=0 AND Id<1056 AND CommitTs > @x;

-- Omni only, separate database. Use three copies of the four-table DDL
-- named ControlT, MoveT, PriorT, a 512-byte payload and the same seed.
-- Fence IDs in sorted order: 14,15,4224,16896,29568,33664,33777,33778.
-- Split PriorT at all eight points before the load. Leave the other two
-- whole. Require 1/1/9 Scan executions on ControlT/MoveT/PriorT.
-- Write all three tables in each commit. ANALYZE, pin, compact, update
-- 14 and 33777 (or the reverse order) as in the four-table comparison.
-- Compact again. Record profiles in each stage listed below.
-- base: current data after these two completed compactions.
-- split: add the same eight points to MoveT and confirm nine executions.
-- repack: wait for another compaction. No user writes since base.
-- rewrite: overwrite the second updated Id once more, Payload only, with
-- seed Id+2*33792. T3 is this new commit timestamp.
-- packed and repeat: profile after each of two more compactions.
-- Check Id=k-1 alone, [k-1,k], and Id=k alone at each fence, even in
-- ControlT. The expected Scan executions are 1/2/1 or 1/1/1.
-- At every stage test >= S, > S, > T1, >= T2 and > T2. Once T3 exists
-- also test > T3-1us and > T3. Use all tables and both count projections
-- and hint settings. Also profile the sum with the hint enabled over
-- each of the nine intervals using integer literals. Range ends are
-- exclusive and the outside endpoints are 0 and 33792.
@{ALLOW_TIMESTAMP_PREDICATE_PUSHDOWN=TRUE}
SELECT COUNT(*),COALESCE(SUM(BYTE_LENGTH(Payload)),0)
FROM MoveT WHERE Id>=14 AND Id<15 AND CommitTs > @x;

-- Use one empty database per trial. Record the last seed commit.
CREATE TABLE ReplayT (
  Id INT64 NOT NULL, A INT64, B INT64, V INT64, Pad STRING(512)
) PRIMARY KEY (Id);
CREATE INDEX ReplayTByA ON ReplayT(A);
CREATE INDEX ReplayTByB ON ReplayT(B);
-- Add these two companion indexes before loading any rows.
CREATE INDEX ReplayTByAId ON ReplayT(A,Id);
CREATE INDEX ReplayTByBId ON ReplayT(B,Id);
-- Insert Id=0..19999 in ascending groups of 2000, A=B=Id%4, V=3*Id,
-- Pad=REPEAT('x',512). ANALYZE and pin. Update only A and B in the same
-- groups, A=Id%1000 and B=(7*Id+3)%1000.
-- Compare these stages in order, with both forward and reverse index order.
-- 1. No manual splits.
-- 2. For ReplayTByAId send three AddSplitPoints records together. Each
--    specifies table ReplayT, index ReplayTByAId, a 2-hour expiration
--    and one Key with parts [0,k] at k=5000,10000,15000. Do the same for
--    ReplayTByBId using [2,k].
-- 3. Now add points for the implicit indexes in ascending order, one RPC
--    per point with two separate Keys, [0] then [k] on ReplayTByA and
--    [2] then [k] on ReplayTByB. Keep all earlier points.
-- 4 and 5. Repeat after each of two successful manual compact_all calls.
SELECT SPLIT_KEY FROM SPANNER_SYS.USER_SPLIT_POINTS ORDER BY SPLIT_KEY;
-- Per index, each time, collect 7 profiles. Repeat with A=0 on both A
-- indexes and B=2 on both B indexes. Bind @lo=0 as INT64. For the
-- quartiles substitute literal [5000*j,5000*(j+1)), j=0..3.
@{AUTO_PARAMETER='OFF'} SELECT COUNT(*) FROM ReplayT@{FORCE_INDEX=ReplayTByA} WHERE A=0 AND Id>=0;
@{AUTO_PARAMETER='OFF'} SELECT COUNT(*) FROM ReplayT@{FORCE_INDEX=ReplayTByA} WHERE A=0 AND Id>=@lo;
@{AUTO_PARAMETER='OFF'} SELECT COUNT(*) FROM ReplayT@{FORCE_INDEX=ReplayTByA} WHERE A>=0 AND Id>=0;
@{AUTO_PARAMETER='OFF'} SELECT COUNT(*) FROM ReplayT@{FORCE_INDEX=ReplayTByA} WHERE A=0 AND Id>=0 AND Id<5000;
-- At each stage issue an exact timestamp read at the last seed commit
-- via all four indexes plus _BASE_TABLE (A=0). Check the returned instant.
SELECT COUNT(*) FROM ReplayT@{FORCE_INDEX=ReplayTByA} WHERE A=0;

-- Separate restart control. Repeat the same DDL, data, ANALYZE and updates
-- on a fresh local database. Send exactly one point per AddSplitPoints RPC
-- for both index forms. Use A=0 at IDs 15000,5000,10000 and B=2 at IDs
-- 10000,15000,5000. Submit the next point on each of the four indexes,
-- then profile all four indexes. Compare the uncut baseline and each of
-- the three rounds, then stop/start the same single-server container,
-- reconnect in a fresh session, run the profiles, call compact_all(),
-- wait for success and profile again. Restart once more and repeat.
-- Check the old snapshot from the same five paths at each stage.
-- For A and B and both index forms run the equality count and the three
-- adjacent-pair probes at k=5000,10000,15000 in that order.
@{AUTO_PARAMETER='OFF'} SELECT COUNT(*) FROM ReplayT@{FORCE_INDEX=ReplayTByA} WHERE A=0 AND Id BETWEEN 4999 AND 5000;

-- Histogram control. On a new copy of WholeT named ProbeT, load one table
-- with the 512-byte payload, using exactly the same 264 groups of 128 IDs.
-- Capture the first and last seed commit timestamps. ANALYZE, pin and compact.
-- Without changing any data, profile at 1,2,4,8,16,32 ranges. To double the
-- range count to n, add the odd multiples of 33792/n. Verify each count with
-- two consecutive full scans. At 32 repeat after another manual compaction.
-- At each step run these ten cases in both orders with the default method,
-- ProbeT@{SCAN_METHOD=ROW} and ProbeT@{SCAN_METHOD=BATCH}. Bind @len=0
-- (INT64) and @x as TIMESTAMP. Use each hint setting in the final three cases.
SELECT SUM(Id) FROM ProbeT;
SELECT COUNT(*) FROM ProbeT;
SELECT COUNT(*) FROM ProbeT WHERE BYTE_LENGTH(Payload)<@len;
SELECT COUNT(*) FROM ProbeT WHERE BYTE_LENGTH(Payload)>@len;
-- Bind to the first seed commit for early and the last seed commit for late.
@{ALLOW_TIMESTAMP_PREDICATE_PUSHDOWN=TRUE}
SELECT COUNT(*) FROM ProbeT WHERE CommitTs >= @x;
-- Bind to the last seed commit for miss.
@{ALLOW_TIMESTAMP_PREDICATE_PUSHDOWN=TRUE}
SELECT COUNT(*) FROM ProbeT WHERE CommitTs > @x;

-- Ranked control. Create a second identical table named StaticRanked.
-- Insert 10,000 rows into each, in a separate DML transaction per table.
CREATE TABLE Ranked (K INT64 NOT NULL, Id INT64 NOT NULL, V INT64 NOT NULL)
  PRIMARY KEY(K, Id);
INSERT INTO Ranked (K,Id,V)
SELECT MOD(i,1000),i,MOD(7*i,10000) FROM UNNEST(GENERATE_ARRAY(0,9999)) i;
-- ANALYZE once and pin. Measure both tables before any manual intervention,
-- after adding points at K=125,250,...,875 to Ranked only, after
-- compact_all(), after adding the same points to StaticRanked, and after
-- compact_all() again. Use full keys [k,k] for K=k, Id=k.
-- A pilot on r6.1 rejected a one-part [125] with INVALID_ARGUMENT
-- (expected two key parts). Exclude that incomplete trial.
-- Repeat in both orders with the default, ROW and BATCH scan methods.
SELECT SUM(Id) FROM Ranked;
SELECT COUNT(*) FROM Ranked;
SELECT COUNT(*) FROM Ranked WHERE V >= 0;
SELECT COUNT(*) FROM Ranked WHERE V < 0;

-- Registration and expiry. In a new database, load ReplayT and both A
-- indexes as above but leave out the B indexes and all updates. ANALYZE
-- and pin. Run the equality and the same three boundary probes on each
-- index for A=0 and A=1 after every step, beginning before any points.
-- 1. In a single RPC per index submit 3 points for A=0 at 15000,5000,10000.
-- 2. Replay the three points one at a time in that order. Profile after each.
-- 3. Add (A=1,Id=5000) on each index. Leave all other settings the same.
-- 4. Set (0,15000) to expire 60 seconds in the past, then (0,10000).
--    Profile after each change. Re-add (0,10000) for two hours and profile.
-- 5. Set all four points to expire in the past, one RPC each in insertion
--    order. Repeat measurements immediately, after a completed compact_all()
--    and after a container restart. Observe the catalog at every step.

-- Empty-table API control. Use the steps in admin-keys.csv with no seed,
-- updates, ANALYZE or workload queries. In each AddSplitPoints record set
-- table=SampleT and the indicated index. Use one RPC for each CSV row.
-- I7-11 = SampleByA, two Keys [7] then [11]. E7-11 = SampleByAId,
-- one Key [7,11]. F5-11 = SampleByA, one Key [5,11] (negative control).
-- Slash separates records in a request. Set expire_time from ttl_seconds.
-- Read all SPLIT_KEY values after every RPC, including errors.
CREATE TABLE SampleT (Id INT64 NOT NULL, A INT64 NOT NULL) PRIMARY KEY (Id);
CREATE INDEX SampleByA ON SampleT(A);
CREATE INDEX SampleByAId ON SampleT(A,Id);
SELECT SPLIT_KEY FROM SPANNER_SYS.USER_SPLIT_POINTS ORDER BY SPLIT_KEY;

-- Separate expiry control, same empty SampleT and both indexes.
-- In admin-expiry.csv, submit each slash-delimited row as one RPC.
-- Use A=3, 5 and 7 in turn. First register Id=22 under A and A+1 on
-- both indexes. Expire Id=99 under A on both indexes without any earlier
-- registration for that Id. Restore the implicit point at Id=22. Expire
-- Id=22 on both indexes for A. Leave A+1 registrations alone throughout.
-- After each RPC read the complete catalog immediately and every 250 ms
-- until four consecutive snapshots of the expected key set agree, with
-- no other writes in between. Preserve the first and confirmed key sets.
SELECT * FROM SPANNER_SYS.USER_SPLIT_POINTS ORDER BY SPLIT_KEY;

-- Same-size histogram control. Use separate tables in one fresh database.
-- Create all eight with columns Id, C, V in that order, all NOT NULL.
-- PairedT uses primary key (C,Id). All other tables use (Id).
-- For PairedT and SingleT use INT64 C=Id%1000 and INT64 V=(7*Id)%10000.
CREATE TABLE PairedT (Id INT64 NOT NULL,C INT64 NOT NULL,V INT64 NOT NULL)
  PRIMARY KEY (C,Id);
-- For the following six tables V is BYTES(4096), from
-- random.Random(Id).randbytes(width) as in the first series.
-- BytesT has INT64 C=Id%1000, width=512.
-- FixedT uses TIMESTAMP C='2001-01-01T00:00:00Z', width=512.
-- OptionT uses the same fixed timestamp plus allow_commit_timestamp=true.
-- WideT, ShortT and EmptyT use OptionT DDL with spanner.commit_timestamp()
-- and widths 512, 64 and 0 respectively.
CREATE TABLE WideT (Id INT64 NOT NULL,
  C TIMESTAMP NOT NULL OPTIONS (allow_commit_timestamp=true),
  V BYTES(4096) NOT NULL) PRIMARY KEY (Id);
-- Write Id=0..9999 in ascending groups of at most 128, one commit per
-- group across all eight tables. ANALYZE once and pin. Measure after
-- loading, then after adding seven points to each table, then again
-- after compact_all(). On PairedT use [k,k] with k=125,250,...,875.
-- Use [j] with j=1250,2500,...,8750 on every other table. Check each
-- layout with two consecutive COUNT(*) profiles first. Test the following
-- with default, ROW and BATCH scan methods in both orders on all tables.
SELECT SUM(Id) FROM PairedT;
SELECT COUNT(*) FROM PairedT;

-- Matched byte totals. Use a new GoogleSQL database and the same seed,
-- scan methods, commit order, profile order and stages as the 10,000-row
-- control above. Copy this schema under the eight names below.
CREATE TABLE SlimT (Id INT64 NOT NULL,C INT64 NOT NULL,V BYTES(4096) NOT NULL)
  PRIMARY KEY (Id);
-- For every row C=Id%1000, V=random.Random(Id).randbytes(width).
-- Set r=floor(Id/1250), numbered from zero. Keep the same seven split
-- points at Id=1250,2500,...,8750 on every table for the last two stages.
-- SlimT=64 bytes, BroadT=512, LevelT=120, MeanT=288.
-- On the other four tables use 64 except for the following 512-byte rows.
-- FirstT uses r=0. OddT uses odd r. EvenT uses even r. StripeT uses even Id.
-- Repeat the queries for each table, with no predicate and no V projection.
SELECT SUM(Id) FROM SlimT;
SELECT COUNT(*) FROM SlimT;

-- Individual range lengths. Start a new database, same schema, C and
-- payload generator. Load consecutive Ids starting at 0. For each length
-- 999,1000,1001,1023,1024,1025,1250,2048 in order, append that number of
-- rows at 64 bytes, then the same number at 512. Commit every 128 rows
-- and the final remainder. All 18,740 rows stay unchanged. ANALYZE once
-- and pin. Run before cuts, after cuts and after compact_all().
CREATE TABLE BandsT (Id INT64 NOT NULL,C INT64 NOT NULL,V BYTES(4096) NOT NULL)
  PRIMARY KEY (Id);
-- Cut at every interior band boundary in order, 8 and then 7 points.
-- Before each stage check the full count and 1 or 16 Scan executions
-- twice, and expect 0 or 15 points listed. Repeat both query orders,
-- with default, ROW and BATCH scan methods. Use INT64 lower and exclusive
-- upper bounds for each of the 16 intervals, even before adding points.
SELECT SUM(Id) FROM BandsT;
SELECT SUM(Id) FROM BandsT WHERE Id >= @lo AND Id < @hi;

-- One-key boundary shifts. Start a new database. Create four tables
-- UniformT, LeftT, RightT, UncutT, all copies of this DDL.
CREATE TABLE UniformT (Id INT64 NOT NULL,C INT64 NOT NULL,V BYTES(4096) NOT NULL)
  PRIMARY KEY (Id);
-- Commit Id=0..7999 in ascending groups of up to 128 shared by all tables.
-- C=Id%1000 and V=random.Random(Id).randbytes(64). ANALYZE and pin once.
-- Seed, split, compact, wide, repack, thin and final are the seven stages.
-- After seed reads, add points 1000*j, j=1..7, on UniformT. On LeftT
-- subtract 1 at odd j. On RightT add 1 at odd j. Leave UncutT unchanged.
-- After split reads, use compact_all(). After compact reads update only V
-- in all four tables, same commit groups, to deterministic 512-byte values.
-- After wide reads compact again. After repack reads write the original
-- 64-byte payloads. After thin reads compact again and run final reads.
-- At every stage check row count twice and Scan executions, check V widths,
-- then use default, ROW and BATCH in both orders on all four tables.
SELECT MIN(BYTE_LENGTH(V)),MAX(BYTE_LENGTH(V)),SUM(Id) FROM UniformT;
SELECT SUM(Id) FROM UniformT;

-- Projection replay. In a new database repeat the entire one-key shift
-- sequence with the following three projections on all four tables
-- and all three scan method settings. Repeat in reverse order. Bind the
-- same two raw BYTES values in every phase. Use independent generators
-- random.Random(1000).randbytes(64) and random.Random(1000).randbytes(512).
SELECT SUM(Id) FROM LeftT;
SELECT SUM(Id), SUM(BYTE_LENGTH(V)) FROM LeftT;
SELECT SUM(Id), SUM(IF(V=@thin,1,0)), SUM(IF(V=@wide,1,0)) FROM LeftT;

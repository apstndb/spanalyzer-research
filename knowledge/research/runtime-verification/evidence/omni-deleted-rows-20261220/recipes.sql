-- Independent GoogleSQL recipes for disposable single-server Omni databases.
-- Use the image tag, architecture and retention for each trial in runtimes.json.
-- For these templates bind @c, @b (SELECT), and @cursor as INT64,
-- INT64, and TIMESTAMP. For DML replace @lo and @hi with quoted IDs
-- and @b with a decimal band literal as used in the trials.
-- Run ANALYZE once after loading and checking any initial split points, before
-- changing rows. Pass the resulting package name and optimizer version "9"
-- through QueryOptions on every designated PROFILE. Read the actual timestamp,
-- counters and results, not just the requested timestamp. Use single-use
-- read-only transactions. Each compaction below waits for CompactDatabase
-- to complete successfully. Capture a separate full-scan execution count
-- with SELECT COUNT(*) and the corresponding FORCE_INDEX for each banded path.

-- asof (7d). The ordered ID for i is 00000000-0000-0000-0000- followed by
-- i padded to 12 decimal digits. Seed 0..40199 in batches of 2,000. Use
-- PENDING, with both timestamps equal to a fixed origin + i microseconds.
-- Take UTC now truncated to whole seconds minus 2 minutes as the origin
-- for asof, and minus 3 minutes for tasks7.
-- Seed the same keys in Cleared. Save the final seed commit. Analyze and compact.
CREATE TABLE Tasks (
  TaskId STRING(36) NOT NULL,
  Status STRING(16) NOT NULL,
  CreatedAt TIMESTAMP NOT NULL OPTIONS (allow_commit_timestamp=true),
  UpdatedAt TIMESTAMP NOT NULL OPTIONS (allow_commit_timestamp=true)
) PRIMARY KEY (TaskId);
CREATE INDEX TasksByStatusCreatedAt ON Tasks (Status, CreatedAt);
CREATE TABLE Cleared (TaskId STRING(36) NOT NULL) PRIMARY KEY (TaskId);

-- Commit these two statements together for each [lo, hi) block of 2,000
-- ordered IDs up to 40,000. Keep the commits after 20,000 and 40,000 (T).
UPDATE Tasks SET Status='DONE', UpdatedAt=PENDING_COMMIT_TIMESTAMP()
WHERE TaskId >= @lo AND TaskId < @hi;
DELETE FROM Cleared WHERE TaskId >= @lo AND TaskId < @hi;

-- Read before and after compaction. Change IDs 40000..40099 together,
-- read again (delta), compact again, then read a fourth time (twice).
-- After each write phase allow two quiet seconds. For each stage repeat
-- three times at seed, halfway, latest change commit, strong, and exact
-- staleness 1s. Also replay the first strong index timestamp after the first
-- compaction and T as prior-end once the latest change commit has advanced.
SELECT TaskId, CreatedAt FROM Tasks@{FORCE_INDEX=TasksByStatusCreatedAt}
WHERE Status='PENDING' ORDER BY CreatedAt LIMIT 100;
SELECT TaskId FROM Cleared ORDER BY TaskId LIMIT 100;

-- tasks7 (7d). Tasks only, 1,000,100 IDs in batches of 4,000. Compact the
-- analyzed seed. Move the first 1,000,000 to DONE in batches of 4,000.
-- Compare the index read above with this cursor at CreatedAt of ID 1000000.
-- Use no hint, TRUE and FALSE for each query, three repetitions before
-- and after another compaction. Also read the pending count and first page
-- at each of the final seed and final update commits, on both occasions.
@{ALLOW_TIMESTAMP_PREDICATE_PUSHDOWN=FALSE}
SELECT TaskId, CreatedAt FROM Tasks@{FORCE_INDEX=TasksByStatusCreatedAt}
WHERE Status='PENDING' AND CreatedAt >= @cursor ORDER BY CreatedAt LIMIT 100;
SELECT COUNT(*) FROM Tasks@{FORCE_INDEX=TasksByStatusCreatedAt}
WHERE Status='PENDING';

-- cross. Use one 1h and one 30d database per build. Seed C=1..6 with
-- Id=0..4095, A=0, Pad=128 copies of 'x'. Analyze. Apply one commit per
-- database with these statements and buffered point deletes for C=2,
-- Id even. Keep the final seed and change timestamps.
CREATE TABLE Items (C INT64 NOT NULL, Id INT64 NOT NULL, A INT64 NOT NULL,
                    Pad STRING(160)) PRIMARY KEY(C,Id);
CREATE INDEX ItemsByA ON Items(C,A);
DELETE FROM Items WHERE C=1 AND MOD(Id,2)=0;
UPDATE Items SET A=1 WHERE C=3 AND MOD(Id,2)=0;
DELETE FROM Items WHERE C=5 AND Id>=1024 AND Id<3072;
UPDATE Items SET Pad='other' WHERE C=6 AND MOD(Id,2)=0;

-- For each C force first _BASE_TABLE, then ItemsByA. Profile both DBs
-- three times initially and after each compaction, plus once in the DB
-- about to be compacted. Compact 30d first on LTS, 1h first on r6.2.
-- Repeat the same aggregate at the two retained timestamps in each stage.
@{AUTO_PARAMETER='OFF'}
SELECT COUNT(*), SUM(Id) FROM Items@{FORCE_INDEX=_BASE_TABLE}
WHERE C=@c AND A=0 AND Id>=0;

-- paired (7d). Six bands numbered 0..5, each initially Id=0..4295, K=0,
-- Txt=32 copies of 's'. Split Ordinary and Covered at (2,0,0),(4,0,0).
-- Split OrdinarySix and CoveredSix at (b,0,0) for b=1..5. Wait for full
-- Scan executions of 1 on the base table, 3 or 6 on each index. Analyze.
CREATE TABLE Ledger (Band INT64 NOT NULL, Id INT64 NOT NULL, K INT64 NOT NULL,
                     Txt STRING(64)) PRIMARY KEY(Band,Id);
CREATE INDEX OrdinarySix ON Ledger(Band,K,Id);
CREATE INDEX CoveredSix ON Ledger(Band,K,Id) STORING (Txt);
CREATE INDEX Ordinary ON Ledger(Band,K,Id);
CREATE INDEX Covered ON Ledger(Band,K,Id) STORING (Txt);

-- One commit per band. The final commit supplies the anchor timestamp.
DELETE FROM Ledger WHERE Band=@b AND Id<4096;
-- Profile each band at the anchor once, compact, repeat twice.
-- Use all four indexes and _BASE_TABLE, changing only the target.
SELECT Id FROM Ledger@{FORCE_INDEX=Ordinary}
WHERE Band=@b AND K=0 AND Id>=0 ORDER BY Id LIMIT 100;
-- Three separate commits. Save each time and its one-microsecond predecessor.
UPDATE Ledger SET Txt='edited' WHERE Band=1 AND Id=4295;
UPDATE Ledger SET K=1 WHERE Band=3 AND Id=4295;
DELETE FROM Ledger WHERE Band=5 AND Id=4295;
-- Compare anchor and strong twice before compaction. Compact, then read
-- anchor, strong and all six commit-boundary snapshots three times each.

-- clocks3 uses only Ordinary and Covered with three ranges, without Id>=0.
-- later also omits the Six indexes. Retain Id>=0, but begin with no manual
-- split. After the three commits and compaction, split both indexes six ways
-- as above, wait for six full-scan executions, then compact once more with
-- no further writes. Sample the eight timestamps/modes twice after each
-- of those three stages.

-- groups (7d). Use two copies, Pack and Cuts, of Ledger with the same data
-- and one index per table, named PackByK or CutsByK on (Band,K). Split only
-- Cuts at (b,0), b=1..5. Analyze and compact. In each band delete Id<4096
-- from both in one commit. Read at the last delete timestamp. Repeat after
-- compaction, again after another compaction, then insert 1 into Other
-- and compact. Also check at the insert timestamp. For all band queries
-- use the Ledger SELECT without Id>=0, targeting the table or its index.
CREATE TABLE Other (Id INT64 NOT NULL) PRIMARY KEY(Id);
-- Apply these four statements on both Pack and Cuts in one commit.
UPDATE Pack SET Txt='new' WHERE Band=1 AND Id=4295;
DELETE FROM Pack WHERE Band=2 AND Id=4295;
UPDATE Pack SET K=1 WHERE Band=3 AND Id=4295;
DELETE FROM Pack WHERE Band=4 AND Id=4096;
-- Read at the last delete timestamp, the new commit and +/-1 microsecond,
-- and strong before and after compaction. Two repeats through delta, then three.

-- family (7d). Define EntryB like EntryA. SeparateEntries has the same
-- columns and key with no parent. Seed six parent rows (Txt='root') and the same six-band
-- data in all three tables. Split Fanout at (2),(4) and SeparateEntries at
-- (2,0),(4,0). Analyze. Delete Id<4096 from all three per band, as above.
CREATE TABLE Fanout (Band INT64 NOT NULL, Txt STRING(64)) PRIMARY KEY(Band);
CREATE TABLE EntryA (Band INT64 NOT NULL, Id INT64 NOT NULL, K INT64 NOT NULL,
                     Txt STRING(64)) PRIMARY KEY(Band,Id),
  INTERLEAVE IN PARENT Fanout ON DELETE CASCADE;
-- Same anchor, compaction and sampling schedule as paired, using these
-- three commits instead. Use each base table and omit the Id>=0 bound.
UPDATE Fanout SET Txt='edited' WHERE Band=1;
UPDATE EntryB SET Txt='edited' WHERE Band=3 AND Id=4295;
UPDATE EntryA SET Txt='edited' WHERE Band=5 AND Id=4295;

-- wide (1h). Same table shape as Ledger, named Spread, with Txt STRING(1024)
-- NOT NULL, no indexes or splits. Load 24 bands with Id=0..6143. Use the
-- base64 of 768 bytes from one Python random.Random(73) generator per trial.
-- Call randbytes(768) once per row in band and ID order, loading 1,024 rows
-- per commit. Analyze. Delete Id<4096 per band as above. Sample the
-- base table without Id>=0. Run the paired schedule with these two commits
-- and two repetitions for the last stage, including both -1us controls.
UPDATE Spread SET Txt='changed' WHERE Band=5 AND Id=6143;
UPDATE Spread SET Txt='changed' WHERE Band=18 AND Id=6143;
SELECT COUNT(*), SUM(LENGTH(Txt)) FROM Spread;

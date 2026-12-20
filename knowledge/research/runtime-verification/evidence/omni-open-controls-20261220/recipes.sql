-- GoogleSQL templates for fresh disposable Omni databases. Run each control
-- separately. Use PROFILE for the measured reads. No elapsed-time comparison.
-- Q8. Write (Id,K) = (i,i) for i = 1..5.
CREATE TABLE P (Id INT64 NOT NULL, K INT64) PRIMARY KEY (Id);

-- Negative DDL control. Submit separately.
CREATE VIEW VWith SQL SECURITY INVOKER AS
WITH X AS (SELECT P.Id AS Id, P.K AS K FROM P)
SELECT X.Id AS Id, X.K AS K FROM X;

-- Remaining Q8 templates run with API version 5, API version 5 plus the
-- statement prefix @{OPTIMIZER_VERSION=5}, and API version 9. Default statistics.
-- The two subquery forms below test rejection of WITH even in an unused CTE.
WITH X AS (SELECT P.Id AS Id FROM P)
SELECT S.Id AS Id FROM
  (WITH X AS (SELECT X.Id AS Id FROM X) SELECT X.Id AS Id FROM X) AS S;
WITH Unused AS (WITH Inn AS (SELECT P.Id AS Id FROM P) SELECT Inn.Id AS Id FROM Inn)
SELECT P.Id AS Id FROM P;

-- inline5dead. Drop WHERE FALSE for 5. Keep just the first 4 or 1 arms for 4 or 1.
-- For cte*, prepend WITH X AS (SELECT K FROM P) and replace FROM P in each arm
-- with FROM X. MIN over the empty input still produces a row containing NULL.
SELECT MIN(v) FROM (
  SELECT MIN(K) AS v FROM P UNION ALL
  SELECT MIN(K) AS v FROM P UNION ALL
  SELECT MIN(K) AS v FROM P UNION ALL
  SELECT MIN(K) AS v FROM P UNION ALL
  SELECT MIN(K) AS v FROM P WHERE FALSE
);

-- Q9. API v9 in each of two databases. No manual splits.
CREATE TABLE T (
  Id INT64 NOT NULL,
  Stamp TIMESTAMP NOT NULL OPTIONS (allow_commit_timestamp=true),
  V BYTES(1024) NOT NULL
) PRIMARY KEY (Id);

-- Id = 0..8191. Set Stamp to the commit timestamp and V to Python
-- random.Random(Id).randbytes(128). First commit all Id % 8 != 0 (t1).
-- Call OmniProbe.analyze() and explicitly select that package for all reads.
-- Only for early, complete OmniProbe.compact(). Leave late uncompacted.
-- Commit the remaining keys (t2), more than a second after t1.
-- Read before and after OmniProbe.compact() in both databases.
-- Substitute a UTC literal for <cutoff> at t1-1us, t1, t2-1us and t2.
-- Also run with FALSE and with the SUM omitted, in all four combinations.
@{ALLOW_TIMESTAMP_PREDICATE_PUSHDOWN=TRUE}
SELECT COUNT(*), SUM(BYTE_LENGTH(V)) FROM T WHERE Stamp > TIMESTAMP '<cutoff>';

-- Q11. API v9, default statistics. Write the following records in one commit.
CREATE TABLE GuardProbes (
  ProbeId INT64 NOT NULL, PartA INT64, PartB INT64 NOT NULL,
  PartC INT64 NOT NULL, LowC INT64 NOT NULL, HighC INT64 NOT NULL,
  Gate BOOL NOT NULL, ExtraTag STRING(MAX), LabelKey STRING(MAX), PartDigest BYTES(32)
) PRIMARY KEY (ProbeId);
CREATE TABLE LeftEntries (
  PartDigest BYTES(32) NOT NULL, PartB INT64 NOT NULL, PartC INT64 NOT NULL, Body STRING(MAX)
) PRIMARY KEY (PartDigest, PartB, PartC);
CREATE TABLE RightEntries (
  PartDigest BYTES(32) NOT NULL, PartB INT64 NOT NULL, PartC INT64 NOT NULL, Body STRING(MAX)
) PRIMARY KEY (PartDigest, PartB, PartC);

-- Use the raw bytes of SHA256('10') for d and SHA256('k1') for e.
-- GuardProbes in declaration order
-- (1,1,10,15,10,30,true,'tag1','alpha',d), (2,1,10,25,10,30,false,'tag2','alpha',d)
-- (3,1,10,25,10,30,true,NULL,NULL,d), (4,NULL,10,15,10,30,true,'tag4','beta',d)
-- For (offset,prefix) = (100,'l') on LeftEntries and (200,'r') on RightEntries
-- (d,10,offset+15,prefix+'1'), (d,10,offset+25,prefix+'2')
-- and (e,10*j-5,offset+j,prefix+str(j+2)) for j = 1..4.

-- Swap the two ARRAY expressions including their aliases. Repeat both
-- orders with AND l.PartC < 120 in the left subquery only.
SELECT p.ProbeId,
  ARRAY(SELECT AS STRUCT l.PartC FROM LeftEntries AS l
        WHERE l.PartDigest = p.PartDigest AND l.PartB = p.PartB ORDER BY l.PartC) AS left_a,
  ARRAY(SELECT AS STRUCT r.PartC FROM RightEntries AS r
        WHERE r.PartDigest = p.PartDigest AND r.PartB = p.PartB ORDER BY r.PartC) AS right_a
FROM GuardProbes AS p WHERE p.Gate ORDER BY p.ProbeId;

-- Q17. API v9. Also create T4 and T5 in the same database.
CREATE TABLE T3 (
  Id INT64 NOT NULL, C INT64 NOT NULL, V BYTES(4096) NOT NULL
) PRIMARY KEY (Id);

-- For each table Tr, r = 3,4,5, seed Id = 0..7999, C = Id % 1000 and V =
-- random.Random(Id).randbytes(512). Call OmniProbe.analyze() once after seeding.
-- Select this package for each PROFILE. For each table call OmniProbe.split()
-- at 1000*j - r*(j%2) for j = 1..7. Check two consecutive full scans.
-- Call OmniProbe.compact(), replace V with random.Random(Id).randbytes(64)
-- for all rows, and complete another compaction before saving N.
SELECT CURRENT_TIMESTAMP();

-- k = 0, 1, 4 cumulative changes per table. First read without edits.
-- Next set C = MOD(C + 1, 1000) for Id = 1000-r and compact the database.
-- Repeat for the three additional keys 1000-r+2000*j, j = 1..3 and compact.
-- At each stage read every table both at N and strong. Independently check C.
SELECT SUM(Id), SUM(BYTE_LENGTH(V)), MIN(BYTE_LENGTH(V)), MAX(BYTE_LENGTH(V)) FROM T3;
SELECT Id FROM T3 WHERE C != MOD(Id, 1000) ORDER BY Id;

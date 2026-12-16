-- GoogleSQL templates for the four measured runs on each build.
-- Each run starts with a new empty single-server database. Use one multiplexed
-- session, strong reads, INT64 binds and PROFILE. Drain every response.
CREATE TABLE ClockRows (
  Id INT64 NOT NULL, Pid INT64 NOT NULL, Score INT64 NOT NULL,
  Pad STRING(1024) NOT NULL
) PRIMARY KEY(Id);
CREATE TABLE ClockMap (Id INT64 NOT NULL, G INT64 NOT NULL) PRIMARY KEY(Id);

INSERT INTO ClockMap (Id,G)
SELECT i, MOD(i,8) FROM UNNEST(GENERATE_ARRAY(0,511)) i;
-- Commit the map once. Then issue eight commits with literal inclusive bounds
-- (0,1023), (1024,2047), ... (7168,8191) in place of @lo and @hi.
INSERT INTO ClockRows (Id,Pid,Score,Pad)
SELECT i, DIV(i,16), MOD(29*i,8192), REPEAT('x',256)
FROM UNNEST(GENERATE_ARRAY(@lo,@hi)) i;

-- Compare before and after. Protect the new analyze_* package with
-- ALTER STATISTICS <name> SET OPTIONS (allow_gc=false).
SELECT package_name, allow_gc FROM information_schema.spanner_statistics ORDER BY package_name;
ANALYZE;
-- For every measured request use QueryOptions optimizer_version="9" and
-- optimizer_statistics_package=<name>. Verify both in queryStats.
-- For n ranges, use AddSplitPoints on ClockRows at j*8192/n for j=1..n-1.
-- Add only new keys, lifetime 2 hours. Check all n-1 keys in the catalog.
SELECT SPLIT_KEY FROM SPANNER_SYS.USER_SPLIT_POINTS ORDER BY SPLIT_KEY;
-- Require 8192 rows and n Scan executions on two consecutive PROFILEs.
SELECT COUNT(*) FROM ClockRows;

-- Prefix every measured statement below with @{AUTO_PARAMETER='OFF'}.
-- For parallel=true or false append ,USE_ADDITIONAL_PARALLELISM=TRUE or
-- ,USE_ADDITIONAL_PARALLELISM=FALSE inside the hint. Omit it for default.
-- matrix at 1 and 8 ranges. endings.csv contains every parameter combination.
-- stop: page. Omit LIMIT for absent k in every applicable template.
SELECT Id FROM ClockRows WHERE Id < @n ORDER BY Id LIMIT @k;
-- sort
SELECT Id FROM ClockRows WHERE Id < @n ORDER BY Score, Id LIMIT @k;
-- filter
SELECT Id FROM ClockRows WHERE Score < @n ORDER BY Id LIMIT @k;
-- desc
SELECT Id FROM ClockRows WHERE Id < @n ORDER BY Id DESC LIMIT @k;
-- offset
SELECT Id FROM ClockRows WHERE Id < @n ORDER BY Id LIMIT @k OFFSET @o;
-- join and apply. Add ,FORCE_JOIN_ORDER=TRUE inside the statement hint.
-- For apply use BATCH_MODE=FALSE. Bind @g=0 for n=64, @g=8 for n=0.
SELECT r.Id FROM ClockRows r
JOIN@{JOIN_METHOD=APPLY_JOIN,BATCH_MODE=TRUE} ClockMap m
ON r.Pid=m.Id WHERE m.G=@g AND r.Id<512 ORDER BY r.Id LIMIT @k;

-- control. For yes bind @n=64, for no bind @n=0.
SELECT EXISTS(SELECT 1 FROM ClockRows WHERE Score<@n);
-- min, fullmin, point (@id=10), full
SELECT MIN(Id) FROM ClockRows;
SELECT MIN(Score) FROM ClockRows;
SELECT Id FROM ClockRows WHERE Id=@id;
SELECT SUM(Id) FROM ClockRows;

-- work at 1, 2, 4, 8 and 16 ranges. For ROW or BATCH append
-- @{SCAN_METHOD=ROW} or @{SCAN_METHOD=BATCH} to the table name.
-- Use @factor=1 and 32. Every result must be 262144.
SELECT SUM(BYTE_LENGTH(SHA256(REPEAT(Pad,@factor)))) FROM ClockRows;

-- confirm at 1 and 8 ranges. For transport use ExecuteSql and
-- ExecuteStreamingSql with @lo in 0, 1024, ..., 7168, @hi=@lo+64,
-- and @k in 64, 65. Require the same ordered sequence of 64 ids.
SELECT Id FROM ClockRows WHERE Id >= @lo AND Id < @hi ORDER BY Id LIMIT @k;

-- confirm. post.csv holds the three projection arguments positive, k and
-- factor. Use @f in 1 and 131072. @n=64, or 0 for the negative EXISTS.
-- min (all substitutes Score for Id)
SELECT BYTE_LENGTH(SHA256(REPEAT(CONCAT('p',CAST(MIN(Id) AS STRING)),@f)))
FROM ClockRows;
-- exists
SELECT BYTE_LENGTH(SHA256(REPEAT(
  IF(EXISTS(SELECT 1 FROM ClockRows WHERE Score<@n),'p','q'),@f)));
-- scalar
SELECT BYTE_LENGTH(SHA256(REPEAT(CAST((
  SELECT Id FROM ClockRows WHERE Score<@n ORDER BY Id LIMIT 1
) AS STRING),@f)));
-- agg and last. Bind @k in 1, 64, 65.
SELECT BYTE_LENGTH(SHA256(REPEAT(CONCAT('p',CAST(SUM(Id) AS STRING)),@f)))
FROM (SELECT Id FROM ClockRows WHERE Id<@n ORDER BY Id LIMIT @k);
SELECT BYTE_LENGTH(SHA256(REPEAT(CAST(SUM(Id) AS STRING),@f)))
FROM (SELECT Id FROM ClockRows WHERE Score<@n ORDER BY Id LIMIT @k);
-- outer and below. Bind @k in 1, 2. Inspect the actual plan before
-- attributing expression placement to the syntax.
SELECT BYTE_LENGTH(SHA256(REPEAT(CAST(Id AS STRING),@f)))
FROM (SELECT Id FROM ClockRows WHERE Score<@n ORDER BY Id LIMIT @k);
SELECT BYTE_LENGTH(SHA256(REPEAT(CAST(Id AS STRING),@f)))
FROM ClockRows WHERE Score<@n ORDER BY Id LIMIT @k;

-- skew at 8 and 32 ranges. Change the cost of processing one winning key
-- or the other 31 multiples of 256. Every row passes the filter.
-- min. For full substitute MIN(Score). For page substitute Id and append
-- ORDER BY Id LIMIT 1. Also test all three without WHERE (first=factor=-).
-- Bind @first=0 or 1 and @f=1 or 3072. Test all three parallelism settings.
SELECT MIN(Id) FROM ClockRows
WHERE IF(MOD(Id,256)=0 AND IF(@first=1,Id=0,Id>0),
         BYTE_LENGTH(SHA256(REPEAT(Pad,@f)))=32,TRUE);

-- swap at 1 and 8 ranges. Bind @n=64, @k=64 or 65 and @slot=32.
-- Both inputs repeat the string '32'. Use @fi=@fo=1 as the baseline.
-- Pass 4096, 32768, 131072 or 393216 to one parameter and 1 to the other.
SELECT BYTE_LENGTH(SHA256(REPEAT(CAST(SUM(v) AS STRING),@fo)))
FROM (
  SELECT IF(Id=@slot, BYTE_LENGTH(SHA256(REPEAT(CAST(Id AS STRING),@fi))),0) AS v
  FROM ClockRows WHERE Id<@n ORDER BY Id LIMIT @k
);

-- wide, after swap at each range count. Bind @n=4096 and @k=4096 or 4097.
-- Use both RPCs and check 4096 ordered rows with 512 'x' characters each.
SELECT Id, REPEAT(Pad,2) AS P FROM ClockRows WHERE Id < @n ORDER BY Id LIMIT @k;

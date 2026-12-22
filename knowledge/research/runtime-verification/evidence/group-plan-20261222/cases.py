"""GoogleSQL statements and deterministic grouping controls."""
from collections import defaultdict

DDL = [
    'CREATE TABLE Ledger (TenantId INT64 NOT NULL, ShardId INT64 NOT NULL, Seq INT64 NOT NULL, Bucket INT64 NOT NULL, Amount INT64 NOT NULL) PRIMARY KEY (TenantId, ShardId DESC, Seq)',
    'CREATE INDEX LedgerByBucket ON Ledger(TenantId, Bucket) STORING (Amount)',
]
COLUMNS = 'TenantId ShardId Seq Bucket Amount'.split()
# IDs are one-based. Bucket cycles inside each shard and resets between shards.
def seed():
    return [(t, h, s, (h * 3 + s) % 7, (t * 17 + h * 5 + s) % 101)
            for t in range(1, 21) for h in range(1, 11) for s in range(1, 51)]

# Group columns, equality constraints, index, aggregate function.
CASES = {
    'leading': ('TenantId', '', '_BASE_TABLE', 'SUM(Amount)'),
    'prefix': ('TenantId, ShardId', '', '_BASE_TABLE', 'SUM(Amount)'),
    'permuted': ('ShardId, TenantId', '', '_BASE_TABLE', 'SUM(Amount)'),
    'gap': ('TenantId, Seq', '', '_BASE_TABLE', 'SUM(Amount)'),
    'gap_fixed': ('TenantId, Seq', 'ShardId = 4', '_BASE_TABLE', 'SUM(Amount)'),
    'suffix': ('ShardId', '', '_BASE_TABLE', 'SUM(Amount)'),
    'suffix_fixed': ('ShardId', 'TenantId = 7', '_BASE_TABLE', 'SUM(Amount)'),
    'partial': ('TenantId, Bucket', '', '_BASE_TABLE', 'SUM(Amount)'),
    'partial_fixed': ('TenantId, Bucket', 'TenantId = 7', '_BASE_TABLE', 'SUM(Amount)'),
    'covered': ('TenantId, Bucket', '', 'LedgerByBucket', 'SUM(Amount)'),
    'unordered': ('Bucket', '', '_BASE_TABLE', 'SUM(Amount)'),
    'range': ('Bucket', 'TenantId = 7', 'LedgerByBucket', 'SUM(Amount)'),
    'max': ('TenantId', '', '_BASE_TABLE', 'MAX(ShardId)'),
}
METHODS = ['auto', 'HASH_GROUP', 'STREAM_GROUP']
def cases():
    for name, (cols, cond, index, aggregate) in CASES.items():
        subset = [dict(zip(COLUMNS, row)) for row in seed()]
        if cond:
            field, value = cond.split(' = ')
            subset = [row for row in subset if row[field] == int(value)]
        groups = defaultdict(list)
        for row in subset:
            key = tuple(row[field] for field in cols.split(', '))
            groups[key].append(row['Amount'] if aggregate == 'SUM(Amount)' else row['ShardId'])
        combine = sum if aggregate == 'SUM(Amount)' else max
        expected = sorted([*k, combine(vals)] for k, vals in groups.items())
        for scan in (['auto', 'TRUE', 'FALSE'] if name == 'max' else ['auto']):
            source = 'Ledger@{FORCE_INDEX=' + index
            if scan != 'auto':
                source += ', GROUPBY_SCAN_OPTIMIZATION=' + scan
            source += '}'
            if cond:
                source += ' WHERE ' + cond
            for method in METHODS:
                hint = '' if method == 'auto' else ' @{GROUP_METHOD=' + method + '}'
                yield name, scan, method, f'SELECT {cols}, {aggregate} FROM {source} GROUP{hint} BY {cols}', expected

STATEMENTS = {
    'read': 'SELECT Amount FROM Ledger WHERE TenantId=1 AND ShardId=1 AND Seq=1',
    'insert': 'INSERT INTO Ledger (TenantId, ShardId, Seq, Bucket, Amount) VALUES (1, 1, 51, 0, 1)',
    'duplicate': 'INSERT INTO Ledger (TenantId, ShardId, Seq, Bucket, Amount) VALUES (1, 1, 1, 0, 1)',
    'update': 'UPDATE Ledger SET Amount=999 WHERE TenantId=1 AND ShardId=1 AND Seq=1',
    'returning': 'UPDATE Ledger SET Amount=999 WHERE TenantId=1 AND ShardId=1 AND Seq=1 THEN RETURN Amount',
    'delete': 'DELETE FROM Ledger WHERE TenantId=1 AND ShardId=1 AND Seq=1',
}

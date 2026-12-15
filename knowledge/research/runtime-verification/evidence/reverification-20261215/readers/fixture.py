"""Derive a fresh multi-query config from the retained SQL. Pass a new scratch directory."""
from pathlib import Path
import json,csv,sys,shutil
h=Path(__file__).resolve().parent.parent/'differential'
s=Path(sys.argv[1]); c={'version':'v1alpha','go':{'package':'main','out':'readers.go'},'catalogs':[],'queries':[]}
ddls={'rowtype':(h/'rowtype.sql').read_text(),'funcs':(h/'funcs.sql').read_text(),'vector':'CREATE TABLE Vectors (Id INT64 NOT NULL, Vec ARRAY<FLOAT32>(vector_length=>3) NOT NULL) PRIMARY KEY(Id);CREATE VECTOR INDEX VecIndex ON Vectors(Vec) OPTIONS (distance_type=\'COSINE\');'}
for group,ddl in ddls.items():
    (s/(group+'.sql')).write_text(ddl)
    c['catalogs'].append({'name':group,'kind':'spanner','ddl':group+'.sql'})
sql={(row['set'],row['case']):row['sql'] for row in csv.DictReader((h/'sql.tsv').open(),delimiter='\t')}
def add(name,group,stmt):
    c['queries'].append(dict(name=name,catalog=group,kind='sql',sql=stmt,result={'struct':name+'Row'}))
for name,group,label in [('WindowExpr','rowtype','window'),('DirectAgg','rowtype','array_agg_struct'),('SearchScore','rowtype','search_score'),('PendingTs','funcs','pending_ts'),('ApproxVec','funcs','approx_vector')]:
    add(name,group,sql[group,label])
for name,group,g,label in [('GuardAgg','rowtype','controls','agg_guard_n'),('ArraySub','rowtype','controls','agg_subquery'),('SearchWhere','funcs','contexts','search_where'),('VectorOrder','vector','contexts','order')]:
    add(name,group,sql[g,label])
add('Baseline','rowtype','SELECT Id, S FROM T ORDER BY Id')
add('GuardUnnamed','rowtype',sql['controls','agg_guard'])
(s/'config.yaml').write_text(json.dumps(c,indent=2)+'\n')

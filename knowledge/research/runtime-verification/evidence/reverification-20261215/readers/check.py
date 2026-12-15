"""Check generated *All calls against literal expected values and observed errors. Rerun on the original captures only."""
from pathlib import Path
import sys,json,csv,hashlib,collections
out=Path(__file__).resolve().parent
work=Path(sys.argv[1])
targets=json.loads((out.parent/'differential/runtimes.json').read_text())
m=[];counts={};images={};sample={}
def value(r,k):
    assert r[k]['Valid']
    return r[k]['Value']
def pair(r):return value(r,'Id'),value(r,'S')
for e,expected in targets.items():
    data=list(map(json.loads,(work/(e+'.jsonl')).read_text().splitlines()))
    identity=data.pop(0)['identity'];images[e]=identity
    assert identity['ObservedByThisProcess'] and all(identity[k]==expected[k]for k in ('RequestedImage','ImageID','Platform'))
    assert len(data)==len({(r['reader'],r['phase'])for r in data})==21
    emu=e.startswith('e')
    fail={'WindowExpr':('InvalidArgument' if emu else 'Unimplemented'),'PendingTs':'InvalidArgument','ApproxVec':'InvalidArgument'}
    if not emu:fail.update({'DirectAgg':'Unimplemented','SearchScore':'InvalidArgument'})
    counts[e]=dict(collections.Counter(r['status']for r in data))
    for r in data:
        k,p=r['reader'],r['phase']
        assert r['status']==fail.get(k,'OK'),(e,k,p,r['status'])
        detail='';n=r.get('n','')
        if r['status']=='OK':
            v=r['values'] or []
            assert len(v)==n
            expected_rows=[]if p=='empty'else[(1,'alpha'),(2,'beta')]
            if k=='Baseline':assert [pair(x) for x in v]==expected_rows
            elif k in ('DirectAgg','ArraySub','GuardAgg','GuardUnnamed'):
                assert n==1
                arr=v[0]['A']
                if k=='DirectAgg' and p=='empty':
                    assert arr is None
                    detail='NULL'
                else:
                    assert arr is not None
                    got=[pair(x) for x in arr]
                    assert sorted(got)==expected_rows
                    if k in ('GuardAgg','ArraySub'):assert got==expected_rows
                    detail='empty array' if not got else 'two typed elements'
            elif k=='SearchScore':
                assert n==int(p=='seeded')*2
                for row in v:
                    value(row,'Hit');value(row,'Sc')
            elif k in ('SearchWhere','VectorOrder'):
                assert n==int(p=='seeded')
                if n:assert value(v[0],'Id')==1
                if n and k=='VectorOrder':assert value(v[0],'Distance')==0
            else:raise AssertionError(k)
        else:
            assert not any(s in r['cause'] for s in ('projects/','/Users/','127.0.0.1','requestID'))
            sample.setdefault(r['cause'],[e,k])
        m.append([e,k,p,r['status'],n,detail])
    print(e,counts[e],flush=True)
def sha(fn):return hashlib.sha256((work/fn).read_bytes()).hexdigest()
with (out/'calls.tsv').open('w',newline='') as f:
    w=csv.writer(f,delimiter='\t',lineterminator='\n');w.writerow('target reader input status rows checked_array'.split());w.writerows(m)
(out/'summary.json').write_text(json.dumps(dict(generated_sha256=sha('readers.go'),config_sha256=sha('config.yaml'),status=counts,images=images,examples=[dict(target=e,reader=k,diagnostic=err)for err,(e,k)in sample.items()]),indent=2)+'\n')

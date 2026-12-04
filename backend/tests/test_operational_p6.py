import json
from app.services.task_storage import TaskStorage
from test_task_history import complete,SCOPE

def test_analytics_use_actual_owner_scoped_records_and_date_ranges(tmp_path):
    store=TaskStorage(tmp_path/'tasks.sqlite3')
    try:
        first=complete(store);second=complete(store,'Synthetic research',False);store.create('b'*64,'Other owner',[])
        assert hasattr(store,'analytics'),'Operational analytics must aggregate retained records'
        actual=store.analytics(SCOPE)
        assert actual['sample_size']==2 and sum(x['count'] for x in actual['outcomes'])==2
        assert sum(x['count'] for x in actual['daily'])==2
        assert store.analytics('c'*64)['sample_size']==0
        assert store.analytics(SCOPE,until=1)['sample_size']==0
        value=store.get(SCOPE,first)
        assert value['fulfilment']['status'] in ('completed','partial','unable_to_answer')
        assert value['finished_at'] and value['operational']['executed_agents']
        with store.connect() as db:assert db.execute('SELECT COUNT(*) FROM tasks WHERE owner=?',(store_owner(SCOPE),)).fetchone()[0]==actual['sample_size']
    finally:store.close()

def store_owner(scope):
    from app.services.task_storage import owner
    return owner(scope)


def test_interrupted_tasks_and_outcome_filters_are_consistent(tmp_path):
    store=TaskStorage(tmp_path/'tasks.sqlite3')
    try:
        identifier=store.create(SCOPE,'Interrupted synthetic request',[]);store.fail(identifier,'Execution was interrupted.')
        assert store.get(SCOPE,identifier)['finished_at'] is not None
        assert store.get(SCOPE,identifier)['fulfilment']['status']=='failed'
        assert store.list(SCOPE,outcome='failed')['total']==1
        assert store.list(SCOPE,outcome='completed')['total']==0
        assert store.analytics(SCOPE)['outcomes']==[{'label':'failed','count':1}]
    finally:store.close()

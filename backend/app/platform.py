"""Versioned, data-only agent and workflow definitions for the travel runtime."""
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Literal,Any
from pydantic import BaseModel,Field,ConfigDict,model_validator
from .contracts import CAPABILITIES, DOMAINS, Task, TaskCapability
from .store import now, uid

VERIFICATION_AGENTS = {'validator': '明鉴', 'semantic_reviewer': '知微'}

agent_context=ContextVar('agent_context',default={})
@contextmanager
def agent_scope(config):
    token=agent_context.set(config or {})
    try:yield
    finally:agent_context.reset(token)

class AgentSpec(BaseModel):
    model_config=ConfigDict(extra='forbid')
    id:str=Field(pattern=r'^[a-zA-Z0-9_-]{1,60}$')
    name:str=Field(min_length=1,max_length=80)
    role:Literal['planner','specialist','validator','semantic_reviewer']='specialist'
    capabilities:list[TaskCapability]=Field(default_factory=list,max_length=7)
    prompt:str=Field(default='',max_length=8000)
    model_name:str=Field(default='',max_length=100,pattern=r'^[A-Za-z0-9_.:/-]*$')
    tool_ids:list[str]=Field(default_factory=list,max_length=30)
    enabled:bool=True
    capacity:int=Field(default=1,ge=1,le=8)
    priority:int=Field(default=0,ge=-100,le=100)
    memory_scope:Literal['task','agent_session']='task'
    memory_turns:int=Field(default=3,ge=1,le=6)
    @model_validator(mode='after')
    def check(self):
        if not self.name.strip():raise ValueError('名称不能为空')
        if self.role=='specialist' and not self.capabilities:raise ValueError('专项Agent至少选择一种能力')
        if self.role=='planner' and self.id!='planner':raise ValueError('主Agent使用固定ID planner')
        if self.role=='planner' and (self.tool_ids or self.capabilities):raise ValueError('主Agent委派查询任务，不直接绑定专项能力或工具')
        if self.id=='planner' and self.role!='planner':raise ValueError('planner必须为主Agent')
        if self.id=='planner' and not self.enabled:raise ValueError('主Agent必须保持启用，专项成员可单独停用')
        if self.role=='planner' and (self.capacity!=1 or self.priority!=0 or self.memory_scope!='task'):raise ValueError('主Agent支持模型和提示词配置；容量、候选优先级和成员记忆适用于专项执行者')
        if self.role in VERIFICATION_AGENTS:
            if not self.enabled:
                raise ValueError('路书校验与复核角色必须保持启用')
            if self.capabilities or self.tool_ids or self.capacity != 1 or self.priority != 0 or self.memory_scope != 'task' or self.memory_turns != 3:
                raise ValueError('校验与复核由路书流程调用，沿用固定的任务配置')
            if self.role == 'validator' and (self.prompt or self.model_name):
                raise ValueError('明鉴使用程序规则进行校验')
        return self

class FlowNode(BaseModel):
    model_config=ConfigDict(extra='forbid')
    id:str=Field(pattern=r'^[A-Za-z0-9_-]{1,40}$')
    kind:Literal['task','sequence','parallel','condition','repeat','subflow']='task'
    capability:Literal['traffic','hotel','weather','spots','food','knowledge']|None=None
    priority:int=Field(default=0,ge=-100,le=100)
    children:list['FlowNode']=Field(default_factory=list,max_length=30)
    otherwise:list['FlowNode']=Field(default_factory=list,max_length=30)
    predicate:Literal['always','has_preference','budget_below','result']='always'
    value:str=Field(default='',max_length=100)
    source_task:str=Field(default='',max_length=200)
    result_path:str=Field(default='',max_length=200)
    operator:Literal['eq','ne','gt','gte','lt','lte','contains','exists']='eq'
    expected:Any=None
    on_unknown:list['FlowNode']=Field(default_factory=list,max_length=30)
    inputs:dict=Field(default_factory=dict)
    times:int=Field(default=1,ge=1,le=3)
    workflow_id:str=Field(default='',max_length=60)

class WorkflowSpec(BaseModel):
    model_config=ConfigDict(extra='forbid')
    id:str=Field(pattern=r'^[A-Za-z0-9_-]{1,60}$')
    name:str=Field(min_length=1,max_length=100)
    description:str=Field(default='',max_length=1000)
    root:FlowNode
    @model_validator(mode='after')
    def check_name(self):
        if not self.name.strip():raise ValueError('流程名称不能为空')
        return self

class RuntimeSettings(BaseModel):
    model_config=ConfigDict(extra='forbid')
    workflow_id:str='travel-default'
    global_concurrency:int=Field(default=3,ge=1,le=12)
    run_concurrency:int=Field(default=3,ge=1,le=8)
    max_attempts:int=Field(default=2,ge=1,le=3)
    repair_rounds:int=Field(default=3,ge=1,le=5)
    scheduling_mode:Literal['static','dynamic']='dynamic'
    aging_cap:int=Field(default=50,ge=0,le=200)
    max_consecutive_tasks_per_run:int=Field(default=4,ge=1,le=32)
    failure_cooldown_seconds:int=Field(default=30,ge=0,le=300)
    failure_threshold:int=Field(default=3,ge=1,le=10)

def default_workflow():
    return WorkflowSpec(id='travel-default',name='默认旅行查询',description='五项外部查询与本地知识检索并行；汇总、验证与修复由旅行运行器接续。',
        root=FlowNode(id='queries',kind='parallel',children=[FlowNode(id=d,capability=d) for d in CAPABILITIES])).model_dump()

def legacy_default_workflow(workflow):
    root=workflow.get('root') or {};children=root.get('children') or []
    return (root.get('kind')=='parallel' and root.get('id')=='queries' and
            [child.get('id') for child in children]==list(DOMAINS) and
            all(child.get('kind','task')=='task' and child.get('capability')==child.get('id') for child in children))

def seed(store):
    existing={r['id'] for r in store.list('platform_agents')}
    # Local knowledge is a built-in planning service, not a configurable agent.
    legacy=next((a for a in store.list('platform_agents') if a.get('id')=='knowledge' and a.get('capabilities')==['knowledge']
                 and not a.get('prompt') and not a.get('tool_ids')),None)
    if legacy:store.delete('platform_agents','knowledge')
    names={'planner':'小序','traffic':'交通查询官','hotel':'住宿查询官','weather':'天气查询官','spots':'景点查询官','food':'餐饮查询官','rental':'租车查询官'}
    for id,name in names.items():
        if id not in existing:
            item=AgentSpec(id=id,name=name,role='planner' if id=='planner' else 'specialist',capabilities=[] if id=='planner' else [id]).model_dump()
            publish(store,'agent',item,None)
    with store.lock:
        agents = store.list('platform_agents')
        registered_roles = {agent['role'] for agent in agents}
        registered_ids = {agent['id'] for agent in agents}
        for role, name in VERIFICATION_AGENTS.items():
            if role in registered_roles:
                continue
            agent_id = role if role not in registered_ids else f'{role}-{uid()}'
            publish(store, 'agent', AgentSpec(id=agent_id, name=name, role=role).model_dump(), None)
    workflows=store.list('platform_workflows');workflow=next((w for w in workflows if w['id']=='travel-default'),None)
    if workflow is None:
        publish(store,'workflow',default_workflow(),None)
    # Only the untouched seed workflow is upgraded; a user-customized default is preserved.
    elif legacy_default_workflow(workflow):
        publish(store,'workflow',default_workflow(),workflow['version'])
    if not store.list('platform_settings'):store.put('platform_settings',dict(id='runtime',version=1,**RuntimeSettings().model_dump()))

def publish(store,kind,body,expected):
    collection='platform_agents' if kind=='agent' else 'platform_workflows'
    with store.lock:
        try:old=store.get(collection,body['id'])
        except KeyError:old=None
        if old and expected!=old['version']:raise ValueError('CONFIG_VERSION_CONFLICT')
        if not old and expected not in (None,0):raise ValueError('CONFIG_VERSION_CONFLICT')
        version=(old['version'] if old else 0)+1
        record={**body,'version':version,'updated_at':now()}
        # Current pointer and immutable revision commit together.
        import json
        with store.db:
            store.db.execute('INSERT INTO records VALUES (?,?,?)',('platform_'+kind+'_versions',body['id']+':'+str(version),json.dumps({**record,'id':body['id']+':'+str(version),'definition_id':body['id']},ensure_ascii=False)))
            store.db.execute('INSERT OR REPLACE INTO records VALUES (?,?,?)',(collection,body['id'],json.dumps(record,ensure_ascii=False)))
        return record

def snapshot(store):
    seed(store)
    settings=store.get('platform_settings','runtime')
    if not any(a['id']=='planner' and a['enabled'] for a in store.list('platform_agents')):raise ValueError('主Agent已停用，请先启用')
    return {'agents':store.list('platform_agents'),'workflows':store.list('platform_workflows'),'settings':settings,'captured_at':now()}


def execution_identity(agent):
    return {'executor_agent_id': agent['id'], 'agent_version': agent['version']} if agent else {}

def compile_workflow(workflow,workflows,req,validate_all=False):
    table={w['id']:w for w in workflows};tasks=[];ids=set();visiting=[]
    def emit(node,deps,prefix,depth,guards=()):
        if depth>8:raise ValueError('工作流嵌套过深')
        key=prefix+node.id
        if node.kind=='task':
            if not node.capability:raise ValueError('任务缺少能力')
            if key in ids:raise ValueError('工作流节点ID重复')
            ids.add(key);tasks.append(Task(task_id=key,capability=node.capability,inputs=node.inputs,priority=node.priority,dependencies=list(deps),guards=list(guards),requirement_version=req.version))
            if len(tasks)>100:raise ValueError('工作流展开超过100项任务')
            return [key]
        if node.kind=='subflow':
            if node.workflow_id not in table:raise ValueError('引用的子流程不存在')
            if node.workflow_id in visiting:raise ValueError('子流程存在循环引用')
            visiting.append(node.workflow_id)
            ends=emit(FlowNode.model_validate(table[node.workflow_id]['root']),deps,key+'__',depth+1,guards);visiting.pop();return ends
        children=node.children
        if node.kind=='condition':
            if node.predicate=='result':
                # Only already-completed predecessors may decide a branch.
                ancestors=set(deps)
                for task in reversed(tasks):
                    if task.task_id in ancestors:ancestors.update(task.dependencies)
                sources=[t for t in tasks if t.task_id in ancestors and (t.task_id==node.source_task or t.task_id.endswith('__'+node.source_task))]
                if len(sources)>1:
                    def proximity(task):
                        count=0
                        for a,b in zip(key.split('__'),task.task_id.split('__')):
                            if a!=b:break
                            count+=1
                        return count
                    nearest=max(map(proximity,sources));sources=[t for t in sources if proximity(t)==nearest]
                if len(sources)!=1:raise ValueError('结果条件必须唯一引用已完成的前置任务：'+node.source_task)
                source=sources[0]
                if any(g not in guards for g in source.guards):raise ValueError('结果条件不能引用可能被跳过的分支任务')
                guard={'condition_id':key,'source_task_id':source.task_id,'path':node.result_path,'operator':node.operator,'expected':node.expected}
                ends=[]
                for branch,items in [('true',node.children),('false',node.otherwise),('unknown',node.on_unknown)]:
                    branch_guards=(*guards,{**guard,'branch':branch})
                    current=list(deps)
                    for child in items:current=emit(child,current,key+'__'+branch+'__',depth+1,branch_guards)
                    ends.extend(current)
                return list(dict.fromkeys(ends))
            if node.predicate=='budget_below':
                try:condition=req.budget_cents<int(node.value)
                except ValueError:raise ValueError('预算条件必须为整数分')
            elif node.predicate=='has_preference':condition=bool(node.value) and any(node.value in p for p in [*req.preferences,*req.hard_constraints])
            else:condition=True
            if validate_all:
                return list(dict.fromkeys(t for label,items in [('yes',children),('no',node.otherwise)] for child in items for t in emit(child,deps,key+'__'+label+'__',depth+1,guards)))
            children=children if condition else node.otherwise
        if not children:return list(deps)
        if node.kind=='parallel':
            return list(dict.fromkeys(t for child in children for t in emit(child,deps,key+'__',depth+1,guards)))
        ends=list(deps)
        iterations=node.times if node.kind=='repeat' else 1
        for i in range(iterations):
            begin=len(tasks)
            for child in children:ends=emit(child,ends,key+'__'+(str(i)+'__' if iterations>1 else ''),depth+1,guards)
            # Intermediate loop results remain in task history, not duplicated facts.
            if i<iterations-1:
                for task in tasks[begin:]:task.publish_result=False
        return ends
    visiting.append(workflow['id']);emit(FlowNode.model_validate(workflow['root']),[],'',0)
    if not tasks:raise ValueError('工作流没有可执行任务')
    return tasks

def validate_workflows(definition,all_definitions):
    from .contracts import Requirements
    req=Requirements(origin='测试',destination='测试',departure='2030-01-01',returning='2030-01-02',people=2,rooms=1,budget_cents=100000)
    # Traverse BOTH condition branches and all subflow links, not only today's branch.
    def visit(node,path,depth):
        if depth>8:raise ValueError('工作流嵌套过深')
        if node.kind=='task' and not node.capability:raise ValueError('任务缺少能力')
        if node.kind!='task' and (node.capability is not None or node.priority!=0):raise ValueError('能力和优先级只能配置在任务节点上')
        if node.kind!='condition' and (node.otherwise or node.predicate!='always' or node.value):raise ValueError('条件及否则分支只能配置在条件节点上')
        if node.kind!='task' and node.inputs:raise ValueError('任务输入只能配置在任务节点上')
        is_result=node.kind=='condition' and node.predicate=='result'
        if not is_result and (node.source_task or node.result_path or node.expected is not None or node.operator!='eq' or node.on_unknown):raise ValueError('结果字段只能配置在执行结果条件上')
        if is_result:
            import re,json
            if not node.source_task or not re.fullmatch(r'[A-Za-z0-9_]+(?:\.[A-Za-z0-9_]+)*',node.result_path):raise ValueError('结果条件需要前置任务和合法的字段路径')
            if node.value:raise ValueError('结果条件使用 expected，不使用 value')
            if not node.children or not node.otherwise or not node.on_unknown:raise ValueError('结果条件必须配置满足、不满足和未知三个分支')
            if len(json.dumps(node.expected,ensure_ascii=False))>4000:raise ValueError('条件比较值过长')
            if node.operator in ('gt','gte','lt','lte') and (type(node.expected) not in (int,float)):raise ValueError('大小比较需要数值 expected')
        if node.kind!='repeat' and node.times!=1:raise ValueError('次数只能配置在循环节点上')
        if node.kind!='subflow' and node.workflow_id:raise ValueError('流程引用只能配置在子流程节点上')
        if node.kind in ('task','subflow') and (node.children or node.otherwise or node.on_unknown):raise ValueError('任务或子流程引用不能同时包含子节点')
        if node.kind=='condition' and node.predicate=='budget_below':
            try:int(node.value)
            except ValueError:raise ValueError('预算条件必须为整数分')
        names=[child.id for child in node.children]
        other=[child.id for child in node.otherwise]
        if len(names)!=len(set(names)) or len(other)!=len(set(other)):raise ValueError('同层节点ID重复')
        unknown=[child.id for child in node.on_unknown]
        if len(unknown)!=len(set(unknown)):raise ValueError('同层节点ID重复')
        if node.kind=='subflow':
            if node.workflow_id in path:raise ValueError('子流程存在循环引用')
            target=next((w for w in all_definitions if w['id']==node.workflow_id),None)
            if not target:raise ValueError('引用的子流程不存在')
            visit(FlowNode.model_validate(target['root']),[*path,node.workflow_id],depth+1)
        for child in [*node.children,*node.otherwise,*node.on_unknown]:visit(child,path,depth+1)
    visit(FlowNode.model_validate(definition['root']),[definition['id']],0)
    table={w['id']:w for w in all_definitions}
    def size(node):
        if node.kind=='task':return 1
        if node.kind=='subflow':return size(FlowNode.model_validate(table[node.workflow_id]['root']))
        yes=sum(size(c) for c in node.children);no=sum(size(c) for c in node.otherwise)
        if node.predicate=='result':return yes+no+sum(size(c) for c in node.on_unknown)
        return max(yes,no) if node.kind=='condition' else yes*(node.times if node.kind=='repeat' else 1)
    if size(FlowNode.model_validate(definition['root']))>100:raise ValueError('工作流最大展开超过100项任务')
    compile_workflow(definition,all_definitions,req,validate_all=True)

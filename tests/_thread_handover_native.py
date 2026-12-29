"""Offline bridge/OMH/stock Kanban fixture. The gateway transport and the model are stand-ins."""
import asyncio
import json
import os
from pathlib import Path
import sqlite3
import sys
from unittest.mock import patch


def run():
    home = Path.cwd()
    assert all(Path(os.environ[name]) == home for name in ('HERMES_HOME', 'HERMES_KANBAN_HOME', 'HOME'))
    assert (home / 'fixture-only').is_file()
    root = Path(__file__).resolve().parents[1]
    sys.path[:0] = [str(root), str(root / 'apps/omher/bridge')]
    import omher_bridge as bridge
    from gateway import session_context
    from hermes_cli import kanban_db as db, plugin_session, projects_db as projects
    from hermes_cli.kanban_db_connect import connect_closing
    from tools.kanban_tools import _handle_create
    from omh.plugin_bundle.omh import main_session as chat, rpc_surface
    from omh.plugin_bundle.omh.hooks import tool_hooks

    frame = json.load(sys.stdin)
    source, bot, main = frame['thread'], frame['bot'], 'main'
    repo = home / 'storage'
    with projects.connect_closing() as con:
        pid = projects.create_project(con, name='demo', folders=[str(repo)], board_slug='default')
    db.init_db()
    with sqlite3.connect(home / 'state.db') as con:
        con.executescript('CREATE TABLE sessions(id,title,cwd,archived); CREATE TABLE messages(id INTEGER PRIMARY KEY, session_id, role, content, timestamp);')
        con.execute('INSERT INTO sessions VALUES (?,?,?,0)', (main, 'Bot Chat', str(home)))
        con.execute('INSERT INTO sessions VALUES (?,?,?,0)', (source, 'Plan', str(repo)))
        for role, line in [('assistant', 'Option A: redesign the screen'), ('tool', 'secret log'),
                           ('user', 'Decision B: save atomically because writes race. Test reload in save.py. Exclude A and UI changes.')]:
            con.execute('INSERT INTO messages(session_id,role,content,timestamp) VALUES(?,?,?,1)', (source,role,line))
    con.close()
    sent = []

    class Gateway:
        async def rpc(self, method, **params):
            if method == 'projects.tree':
                return {'projects': [dict(id=pid,label='Demo',path=str(repo),sessionIds=[source])]}
            if method == 'plugin.omh.stage_thread_handover':
                return dict(rpc_surface._RPC_HANDLERS)['stage_thread_handover'](params, session_id=params['session_id'])
            assert method == 'prompt.submit' and params['queued'] and params['session_id'] == main
            sent.append(params['text'])
            return {'status':'queued'}

    desktop = bridge.Bridge(token='test', hermes_home=home)
    socket = object()
    desktop.clients = {socket}
    desktop.local_desktop = True
    conn = bridge.Conn(dict(name=bot, path=str(home)))
    desktop.conns[bot] = conn
    conn.client = Gateway()
    conn.main_id = conn.main_stored = main
    conn.in_turn = True
    conn.folders[source] = bridge.FolderChat(source, str(repo), source, source, kind='thread')
    bridge.record_thread(desktop.omher_home, bot, source)
    frame['project'] = pid

    def send(p):
        return asyncio.run(desktop.op_thread_handover(p, socket))

    result = send(frame)
    assert result['state'] == 'queued', result
    conn.in_turn = False
    session = {'HERMES_SESSION_PLATFORM':'local', 'HERMES_SESSION_CHAT_ID':main}
    with patch.object(plugin_session, 'session_source', return_value='cli'), patch.object(
        session_context, 'bound_session_env', side_effect=lambda key: session.get(key, '')
    ), patch.object(chat, '_nobody', return_value=''):
        opened = chat.open_turn(turn_id='turn', session_id=main, user_message=sent[0], hermes_home=home)
        assert opened and 'context' in opened, opened
        tools = chat.llm_request_middleware(turn_id='turn', request={
            'messages':[{'role':'user','content':sent[0]}],
            'tools':[{'name':k} for k in ('kanban_create','write_file','terminal')]})['request']
        prompt = tools['messages'][-1]['content']
        context = json.loads(prompt.splitlines()[-1])
        assert context['latest'] == frame['text'][10:] and context['source'] == source
        assert 'secret log' not in prompt
        decision, = [line for kind, line in context['references'] if kind == 'prior user' and line.startswith('Decision B')]
        assert [t['name'] for t in tools['tools']] == ['kanban_create']
        check = context['latest'].startswith('Verify')
        goal = 'Verify feasibility only, without implementation' if check else 'Atomic save and reload regression only'
        constraint = 'No code changes' if check else 'Exclude A and UI changes'
        proposal = 'Reply: Checking.\nScope: ' + json.dumps(['one',context['latest'],'owner']) + '\nRepository: save.py\n'
        proposal += f'Goal: {goal}\nConstraints: {constraint}\nDone when: `test -s report.md`\nEvidence: reload result\nKnown facts: {decision}'
        args = dict(title=goal, project=pid, body=proposal, assignee='default', workspace_kind='worktree')
        change = tool_hooks.pre_tool_call(turn_id='turn', session_id=main, tool_name='kanban_create', args=args, tool_call_id='call')
        assert change and change['action'] == 'modify', change
        args.update(change['args'])
        created = json.loads(_handle_create(args))
        assert created.get('project_id') == pid, created
        # Drop the answer entirely. Only the persisted idempotency key can recover this task.
        chat.ended(dict(turn_id='turn'))
    with connect_closing() as con:
        task, = db.list_tasks(con)
        assert task.workspace_path == str(repo) and task.id == created['task_id']
        assert all(x in task.body for x in (goal, constraint, decision, source, context['latest']))
        async def show(p):
            assert p['task'] == task.id and p['board'] == 'default' and p['bot'] == bot
            return {'task': dict(title=task.title, status=task.status)}
        desktop.op_kanban_show = show
        receipt = send(frame)
        assert receipt['task'] == task.id and receipt['state'] == 'filed', receipt
        assert send({k:v for k,v in frame.items() if k != 'text'}) == receipt
        assert len(sent) == len(db.list_tasks(con)) == 1
        print(json.dumps(dict(receipt=receipt, body=task.body, submissions=len(sent), cards=len(db.list_tasks(con)))))


if __name__ == '__main__':
    run()

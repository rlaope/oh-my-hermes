import asyncio
import gc
import socket
import unittest
from types import SimpleNamespace
from unittest import mock

from test_bridge import Env, GatewayClientError, ob


class Resilience(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.env = Env()
        self.addCleanup(self.env.tmp.cleanup)
        self.b = self.env.bridge
        self.addAsyncCleanup(self.b.close)
        self.b._maybe_schedule_discord_emoji_sync = lambda bot: None
        self.c = await self.b._conn('kami')
        self.b.emit = mock.AsyncMock()

    async def test_picker_timeout(self):
        async def slow(*args, **kwargs):
            raise GatewayClientError('Gateway request timed out after it was sent') from TimeoutError()

        loop = asyncio.get_running_loop()
        warnings = []
        loop.set_exception_handler(lambda loop, ctx: warnings.append(ctx['message']))
        self.addCleanup(loop.set_exception_handler, None)
        client = self.c.client
        self.c.in_turn = True
        with mock.patch.object(client, 'rpc', slow):
            with self.assertRaises(ob.BridgeError) as error:
                await self.b.op_models_options({'bot': 'kami'})
        gc.collect()
        self.assertIs(self.c.client, client)
        self.assertTrue(self.c.in_turn)
        self.assertEqual(error.exception.code, 'timeout')
        self.assertFalse(warnings)
        self.assertFalse(self.b._models_inflight)

    async def test_dead_socket_without_notification(self):
        sock = socket.socket()
        self.addCleanup(sock.close)
        transport = SimpleNamespace(get_extra_info=lambda key: sock)
        self.c.client.websocket = SimpleNamespace(transport=transport)
        old = self.c.client
        self.env.ready.add('kami')
        with mock.patch.object(ob, 'RECOVER_POLL', (.005, .02)):
            await asyncio.gather(*(self.b._check_connection(self.c) for _ in range(3)))
            async with asyncio.timeout(1):
                while not self.c.connected:
                    await asyncio.sleep(.005)
        self.assertIsNot(old, self.c.client)
        self.assertEqual(self.env.endpoints, [None, 'endpoint-kami'])
        self.assertFalse(self.b._recovering)
        self.assertEqual(sum(call.args[0] == 'bot.restarted' for call in self.b.emit.await_args_list), 1)

    async def test_change_scope(self):
        other = await self.b._conn('default')
        self.b.emit.reset_mock()
        now = [100.0]
        self.b.clock = lambda: now[0]
        payload = {'profiles': ['kami'], 'broadcast_id': 'epoch:1'}
        for _ in range(2):
            for conn in (self.c, other):
                await self.b._on_frame(conn, {'method': 'event', 'params': {'type': 'sessions.changed', 'payload': payload}})
            now[0] += 3
        self.assertEqual([call.args for call in self.b.emit.await_args_list], [('elsewhere.update', 'kami')])
        await self.b._on_frame(other, {'method': 'event', 'params': {'type': 'sessions.changed', 'payload': {}}})
        self.assertEqual(self.b.emit.await_count, 2)

    async def test_parallel_reads(self):
        rpc = self.c.client.rpc = mock.AsyncMock(return_value={'sessions': [{'id': 'a', 'source': 'telegram'}]})
        rows = await asyncio.gather(*(self.b._elsewhere_rows(self.c) for _ in range(5)))
        self.assertEqual(rpc.await_count, 3)
        rows[0][0]['url'] = 'changed'
        self.assertNotIn('url', rows[1][0])
        await self.b._elsewhere_rows(self.c)
        self.assertEqual(rpc.await_count, 6)

    async def test_closed_websocket_recovery_and_retry(self):
        from websockets.asyncio.client import connect
        from websockets.asyncio.server import serve

        end = asyncio.Event()

        async def gateway(ws):
            await end.wait()
            await ws.close()

        attempts = 0
        async def probe(path):
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                await asyncio.Event().wait()
            return 'endpoint-kami'

        self.b.gateway_probe = probe
        self.b.connect_timeout = .1
        self.c.main_id = 'old'
        async with serve(gateway, '127.0.0.1', 0) as server:
            port = server.sockets[0].getsockname()[1]
            ws = await self.c.stack.enter_async_context(connect(f'ws://127.0.0.1:{port}'))
            self.c.client.websocket = ws
            await self.b._check_connection(self.c)
            self.assertTrue(self.c.connected)
            end.set()
            await asyncio.wait_for(ws.wait_closed(), 2)
            with mock.patch.object(ob, 'RECOVER_POLL', (.005, .02)):
                await self.b._check_connection(self.c)
                async with asyncio.timeout(2):
                    while not self.c.connected:
                        await asyncio.sleep(.01)
        self.assertEqual(attempts, 2)
        self.assertEqual(self.env.endpoints, [None, 'endpoint-kami'])
        self.assertIsNone(self.c.main_id)

    async def test_real_loss_during_model_read(self):
        self.c.client.rpc = mock.AsyncMock(side_effect=GatewayClientError('disconnected'))
        with self.assertRaises(ob.BridgeError) as error:
            await self.b.op_models_options({'bot': 'kami'})
        self.assertEqual(error.exception.code, 'bot_offline')
        self.assertFalse(self.c.connected)

    async def test_poll_handoff(self):
        self.b.local_desktop = True
        self.c.elsewhere_sig = []
        self.b.clock = lambda: 10
        rpc = self.c.client.rpc = mock.AsyncMock(return_value={'sessions': [{'id': 'a', 'source': 'telegram'}]})
        await self.b.poll_elsewhere_once()
        snapshot = self.b.emit.await_args.kwargs['snapshot']
        args = {'bot': 'kami', 'snapshot': snapshot}
        result = await self.b.op_elsewhere_list(args)
        self.assertEqual(result['sessions'][0]['id'], 'a')
        self.assertEqual(rpc.await_count, 3)
        other = await self.b._conn('default')
        other.client.rpc = mock.AsyncMock(return_value={'sessions': []})
        self.assertEqual(await self.b.op_elsewhere_list(dict(args, bot='default')), {'sessions': []})
        self.assertEqual(other.client.rpc.await_count, 3)
        await self.b._elsewhere_changed(self.c)
        await self.b.op_elsewhere_list(args)
        self.assertEqual(rpc.await_count, 6)
        self.c.elsewhere_sig = []
        await self.b.poll_elsewhere_once()
        args['snapshot'] = self.c.elsewhere_snapshot[0]
        self.b.clock = lambda: 12
        await self.b.op_elsewhere_list(args)
        self.assertEqual(rpc.await_count, 12)

    async def test_cancellation_and_event_invalidation(self):
        started, release = asyncio.Event(), asyncio.Event()
        calls = []

        async def hold(method, **kwargs):
            calls.append(method)
            if len(calls) <= 3:
                started.set()
                await release.wait()
            return {'sessions': []}

        self.c.client.rpc = hold
        first, second = [asyncio.create_task(self.b._elsewhere_rows(self.c)) for _ in range(2)]
        await asyncio.wait_for(started.wait(), 2)
        first.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await first
        await self.b._elsewhere_changed(self.c)
        await asyncio.wait_for(self.b._elsewhere_rows(self.c), 1)
        self.assertEqual(len(calls), 6)
        release.set()
        await second
        self.assertIsNone(self.c.elsewhere_refresh)

    async def test_change_during_details(self):
        entered, finish = asyncio.Event(), asyncio.Event()

        async def details(*args):
            entered.set()
            await finish.wait()
            return {}

        self.c.client.rpc = mock.AsyncMock(return_value={'sessions': []})
        with mock.patch.object(ob.asyncio, 'to_thread', details):
            pending = asyncio.create_task(self.b._elsewhere(self.c))
            await asyncio.wait_for(entered.wait(), 1)
            await self.b._elsewhere_changed(self.c)
            finish.set()
            with self.assertRaises(ob.BridgeError) as error:
                await pending
        self.assertEqual(error.exception.code, 'superseded')

    async def test_foreground_reconnect_during_cleanup(self):
        entered, release = asyncio.Event(), asyncio.Event()
        self.c.main_id = 'old'
        self.c.in_turn = True

        async def close_old():
            entered.set()
            await release.wait()

        async def receive(event, name, **fields):
            if event == 'bot.restarted' and fields['ok']:
                await self.b.op_chat_open({'bot': name})

        self.b.emit.side_effect = receive
        self.c.stack.push_async_callback(close_old)
        cleanup = asyncio.create_task(self.b._drop(self.c, reason='old gateway'))
        try:
            await asyncio.wait_for(entered.wait(), 1)
            await asyncio.wait_for(asyncio.gather(self.b._conn('kami'), self.b._conn('kami')), 2)
            replacement = self.c.client
            self.c.in_turn = True
        finally:
            release.set()
            await cleanup
        self.assertEqual(self.b.emit.await_args_list, [
            mock.call('bot.status', 'kami', status='online', running=False),
            mock.call('bot.restarted', 'kami', ok=True),
        ])
        self.assertEqual(self.env.connects, ['kami', 'kami'])
        self.assertIs(self.c.client, replacement)
        self.assertEqual(len(replacement.find('session.resume')), 1)
        self.assertFalse(replacement.find('session.create'))
        self.assertIsNotNone(self.c.main_id)
        self.assertTrue(self.c.in_turn)
        self.assertFalse(self.c.lost or self.c.failed_msg or self.b._recovering)

    async def test_watcher_waits_for_reattachment(self):
        await self.b._drop(self.c)
        self.c.failed_at = -1e9
        self.b.emit.reset_mock()
        rpc = mock.AsyncMock(return_value={'sessions': []})

        async def poll_during_online(event, name, **fields):
            if event == 'bot.status' and fields['status'] == 'online':
                self.c.client.rpc = rpc
                await self.b.poll_elsewhere_once()

        self.b.emit.side_effect = poll_during_online
        await self.b._conn('kami')
        rpc.assert_not_awaited()
        await self.b.poll_elsewhere_once()
        self.assertEqual(rpc.await_count, 3)
        self.assertEqual([call.args[0] for call in self.b.emit.await_args_list],
                         ['bot.status', 'bot.restarted', 'elsewhere.update'])

    async def test_replaced_while_announcing_online(self):
        await self.b._drop(self.c)
        self.c.failed_at = -1e9
        self.b.emit.reset_mock()

        async def drop_again(event, name, **fields):
            if event == 'bot.status' and fields['status'] == 'online':
                await self.b._drop(self.c, reason='second')

        self.b.emit.side_effect = drop_again
        with self.assertRaises(ob.BridgeError) as error:
            await self.b._conn('kami')
        self.assertEqual(error.exception.code, 'lost')
        self.assertEqual(self.c.failed_msg, 'second')
        self.assertTrue(self.c.lost)
        self.assertFalse(any(call.args[0] == 'bot.restarted' for call in self.b.emit.await_args_list))

    async def test_offline_change_reaches_panel_once(self):
        self.b.local_desktop = True
        self.b.clock = lambda: 100.0
        self.c.client.rpc = mock.AsyncMock(return_value={'sessions': [{'id': 'old', 'source': 'telegram'}]})
        await self.b.poll_elsewhere_once()
        panel = []

        async def receive(event, name, **fields):
            if event == 'elsewhere.update':
                result = await self.b.op_elsewhere_list({'bot': name, **fields})
                panel.append([row['id'] for row in result['sessions']])

        self.b.emit = receive
        await self.b._drop(self.c)
        self.c.failed_at = -1e9
        await self.b._conn('kami')
        rpc = self.c.client.rpc = mock.AsyncMock(return_value={'sessions': [{'id': 'new', 'source': 'telegram'}]})
        await self.b.poll_elsewhere_once()
        self.assertEqual(panel, [['new']])
        self.assertEqual(rpc.await_count, 3)
        await self.b.poll_elsewhere_once()
        self.assertEqual(panel, [['new']])
        self.assertEqual(rpc.await_count, 6)

    async def test_cleanup_does_not_report_a_later_loss(self):
        entered, release = asyncio.Event(), asyncio.Event()

        async def close_old():
            entered.set()
            await release.wait()

        self.c.stack.push_async_callback(close_old)
        cleanup = asyncio.create_task(self.b._drop(self.c, reason='first'))
        try:
            await asyncio.wait_for(entered.wait(), 1)
            await self.b._conn('kami')
            await self.b._drop(self.c, reason='second')
        finally:
            release.set()
            await cleanup
        self.assertEqual(self.c.failed_msg, 'second')
        self.assertEqual(self.b.emit.await_args_list, [
            mock.call('bot.status', 'kami', status='online', running=False),
            mock.call('bot.restarted', 'kami', ok=True),
            mock.call('bot.status', 'kami', status='offline', running=False),
        ])

    async def test_recovery_poll_retries_and_clears_empty_panel(self):
        self.b.local_desktop = True
        await self.b._drop(self.c)
        self.c.failed_at = -1e9
        await self.b._conn('kami')
        self.b.emit.reset_mock()
        rpc = self.c.client.rpc = mock.AsyncMock(side_effect=ValueError('temporary'))
        await self.b.poll_elsewhere_once()
        self.b.emit.assert_not_awaited()
        rpc.side_effect = None
        rpc.return_value = {'sessions': []}
        await self.b.poll_elsewhere_once()
        self.b.emit.assert_awaited_once_with('elsewhere.update', 'kami', snapshot=mock.ANY)
        result = await self.b.op_elsewhere_list({'bot': 'kami', **self.b.emit.await_args.kwargs})
        self.assertEqual(result, {'sessions': []})
        self.assertEqual(rpc.await_count, 6)

    async def test_restart_during_chat_history(self):
        history, finish = asyncio.Event(), asyncio.Event()
        closing, release = asyncio.Event(), asyncio.Event()
        original = asyncio.to_thread
        fresh = []

        async def hold(fn, *args, **kw):
            if fn is ob._chat_history and not history.is_set():
                history.set()
                await finish.wait()
            return await original(fn, *args, **kw)

        async def close_old():
            closing.set()
            await release.wait()

        async def receive(event, name, **fields):
            if event == 'bot.restarted' and fields['ok']:
                for peek in (False, True):
                    fresh.append(asyncio.create_task(self.b.op_chat_open({'bot': name, 'existing_only': peek})))
                await asyncio.sleep(0)

        self.b.emit.side_effect = receive
        self.c.stack.push_async_callback(close_old)
        self.enterContext(mock.patch.object(ob.asyncio, 'to_thread', hold))
        async with asyncio.timeout(4):
            old = asyncio.create_task(self.b.op_chat_open({'bot': 'kami'}))
            await history.wait()
            joined = asyncio.create_task(self.b.op_chat_open({'bot': 'kami', 'existing_only': True}))
            cleanup = asyncio.create_task(self.b._drop(self.c, reason='old gateway'))
            try:
                await closing.wait()
                await self.b._conn('kami')
                finish.set()
                replies = await asyncio.gather(old, joined, *fresh, return_exceptions=True)
            finally:
                finish.set()
                release.set()
                await cleanup
        self.assertEqual(len(fresh), 2)
        self.assertEqual(len(self.c.client.find('session.resume')), 1, replies)
        self.assertFalse(self.c.client.find('session.create'))
        self.assertIsNotNone(self.c.main_id)
        self.assertEqual([r.code for r in replies[:2]], ['lost', 'lost'])
        self.assertEqual([r.result['session_id'] for r in replies[2:]], [self.c.main_id] * 2)
        self.assertEqual(len(self.c.client.find('process.list')), 1)
        self.assertFalse(self.b._opening)

    async def test_recovery_snapshot_crosses_attach(self):
        self.b.local_desktop = True
        self.b.clock = lambda: 100.0
        self.c.client.sessions = [{'id': 'old', 'source': 'telegram'}]
        await self.b.poll_elsewhere_once()
        await self.b._drop(self.c)
        self.c.failed_at = -1e9
        await self.b._conn('kami')
        self.c.client.sessions = [{'id': 'new', 'source': 'telegram'}]
        resume, attach = asyncio.Event(), asyncio.Event()
        details, finish = asyncio.Event(), asyncio.Event()
        original, rpc = asyncio.to_thread, self.c.client.rpc
        snapshots = []

        async def hold(fn, *args, **kw):
            if fn is ob.read_session_facts:
                details.set()
                await finish.wait()
            return await original(fn, *args, **kw)

        async def delay(method, **params):
            if method == 'session.resume':
                resume.set()
                await attach.wait()
            return await rpc(method, **params)

        async def receive(event, name, **fields):
            if event == 'elsewhere.update':
                snapshots.append({'bot': name, **fields})

        self.b.emit.side_effect = receive
        self.c.client.rpc = delay
        async with asyncio.timeout(4):
            with mock.patch.object(ob.asyncio, 'to_thread', hold):
                opened = asyncio.create_task(self.b.op_chat_open({'bot': 'kami'}))
                await resume.wait()
                await self.b.poll_elsewhere_once()
                self.assertEqual(len(snapshots), 1)
                panels = [asyncio.create_task(self.b.op_elsewhere_list(snapshots[0])) for _ in range(5)]
                await details.wait()
                attach.set()
                await opened
                finish.set()
                errors = await asyncio.gather(*panels, return_exceptions=True)
                for result in errors:
                    self.assertIsInstance(result, ob.BridgeError)
                    self.assertEqual(result.code, 'superseded')
        await asyncio.gather(*(self.b.poll_elsewhere_once() for _ in range(5)))
        self.assertEqual(len(snapshots), 2)
        self.assertNotEqual(snapshots[0], snapshots[1])
        results = await asyncio.gather(*(self.b.op_elsewhere_list(snapshots[1]) for _ in range(5)))
        self.assertEqual([[a['id'] for a in r['sessions']] for r in results], [['new']] * 5)
        self.assertEqual(len(self.c.client.find('session.active_list')), 2)
        for _ in range(2):
            await self.b.poll_elsewhere_once()
        self.assertEqual(len(snapshots), 2)
        self.assertFalse(self.c.elsewhere_resync)

    async def test_replacement_cannot_rearm_itself(self):
        self.b.local_desktop = True
        self.c.elsewhere_resync = True
        self.c.client.sessions = [{'id': 'one', 'source': 'telegram'}]
        original = asyncio.to_thread

        async def move_main(fn, *args, **kw):
            if fn is ob.read_session_facts:
                self.c.main_id = 'one' if not self.c.main_id else 'two'
            return await original(fn, *args, **kw)

        with mock.patch.object(ob.asyncio, 'to_thread', move_main):
            for _ in range(2):
                await self.b.poll_elsewhere_once()
                with self.assertRaises(ob.BridgeError) as error:
                    await self.b.op_elsewhere_list({'bot': 'kami', **self.b.emit.await_args.kwargs})
                self.assertEqual(error.exception.code, 'superseded')
        self.assertFalse(self.c.elsewhere_resync)
        self.assertEqual(self.b.emit.await_count, 2)
        await self.b.poll_elsewhere_once()
        await self.b.poll_elsewhere_once()
        self.assertEqual(self.b.emit.await_count, 3)

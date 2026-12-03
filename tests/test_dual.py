from contextlib import closing
from urllib.parse import urlencode

from board.storage import open_database, read_transaction
from catalog.terminals import BusinessError
from dual.paths import build_edge_map, enumerate_simple_paths, qualified_options, validate_walk
from tests import LiveSchool


class DualPathLogicTests(LiveSchool):
    def _edge_map(self):
        edges = [
            {'pair': ['A', 'B'], 'receipt': 'W-1'}, {'pair': ['B', 'C'], 'receipt': 'W-2'},
            {'pair': ['B', 'E'], 'receipt': 'W-3'}, {'pair': ['C', 'E'], 'receipt': 'W-4'},
            {'pair': ['A', 'E'], 'receipt': 'W-5'},
        ]
        return build_edge_map(edges)

    def test_enumerate_simple_paths_orders_walks(self):
        paths = enumerate_simple_paths(self._edge_map(), 'A', 'C')
        self.assertEqual(paths, [('W-1', 'W-2'), ('W-1', 'W-3', 'W-4'),
                                 ('W-5', 'W-3', 'W-2'), ('W-5', 'W-4')])

    def test_qualified_requires_disjoint_partner(self):
        # 只有 AB-BC 与 AE-EC 互不共用；两条含 B-E 的通路都没有独立搭档
        options = qualified_options(self._edge_map(), 'A', 'C')
        self.assertEqual(options, [['W-1', 'W-2'], ['W-5', 'W-4']])

    def test_three_disjoint_paths_qualify_more_walks(self):
        edge_map = self._edge_map()
        edge_map[('A', 'D')] = 'W-6'
        edge_map[('C', 'D')] = 'W-7'
        options = qualified_options(edge_map, 'A', 'C')
        self.assertIn(['W-1', 'W-2'], options)
        self.assertIn(['W-1', 'W-3', 'W-4'], options)  # ABEC 与 AD-DC 不共用，转为合格
        self.assertIn(['W-6', 'W-7'], options)

    def test_validate_walk_rejects_bad_sequences(self):
        edge_map = self._edge_map()  # 期望板含 A-E(W-5) 等五条实接
        # 在 Bridge/2 上按同序造齐 W-1..W-5 原据，使原号均可查，失格才会走到走查逻辑
        self.post('/catalog/revisions', {
            'model': 'Bridge', 'revision': '2', 'terminals': 'A B C D E',
            'allowed_edges': 'A B\nB C\nB E\nE C\nA E'}, 201)
        self.post('/catalog/benches', {'bench_id': 'T01', 'board_type': 'Bridge/2'}, 201)
        draft = self.post('/drafts/preview', {
            'board_type': 'Bridge/2', 'class_name': '走查班', 'plan_edges': '', 'measurement_pairs': 'A C'}, 200)
        self.post('/instructions/issue', {'draft_id': draft['draft_id'], 'edition': draft['edition']}, 201)
        self.post('/boards/load', {'bench_id': 'T01', 'board_id': 'P01', 'instruction_id': 'I-1'}, 201)
        for pair in (('A', 'B'), ('B', 'C'), ('B', 'E'), ('E', 'C'), ('A', 'E')):
            self.post('/boards/P01/wire', {'action': 'connect', 'a': pair[0], 'b': pair[1]}, 201)
        with closing(open_database(self.database)) as db:
            with read_transaction(db):
                # 重复实接在走查前即被拦
                with self.assertRaises(BusinessError) as raised:
                    validate_walk(db, edge_map, 'A', 'C', ['W-1', 'W-1'])
                self.assertEqual(raised.exception.status, 409)
                # W-5(A-E) 与 W-2(B-C) 互不相接：走查断点 -> 409
                with self.assertRaises(BusinessError) as raised:
                    validate_walk(db, edge_map, 'A', 'C', ['W-5', 'W-2'])
                self.assertEqual(raised.exception.status, 409)
                # 只走一段未达末端 -> 409
                with self.assertRaises(BusinessError) as raised:
                    validate_walk(db, edge_map, 'A', 'C', ['W-1'])
                self.assertEqual(raised.exception.status, 409)
                # 未知原号 -> 404
                with self.assertRaises(BusinessError) as raised:
                    validate_walk(db, edge_map, 'A', 'C', ['W-999'])
                self.assertEqual(raised.exception.status, 404)


class DualRoundTests(LiveSchool):
    def _dual_classroom(self, *, extra=()):
        self.post('/catalog/revisions', {
            'model': 'Bridge', 'revision': '2', 'terminals': 'A B C D E',
            'allowed_edges': 'A B\nB C\nB E\nE C\nA E\nA D\nD C'}, 201)
        self.post('/catalog/benches', {'bench_id': 'T01', 'board_type': 'Bridge/2'}, 201)
        draft = self.post('/drafts/preview', {
            'board_type': 'Bridge/2', 'class_name': '双路验通课', 'plan_edges': 'A B\nB C',
            'measurement_pairs': 'A C'}, 200)
        self.post('/instructions/issue', {'draft_id': draft['draft_id'], 'edition': draft['edition']}, 201)
        self.post('/boards/load', {'bench_id': 'T01', 'board_id': 'P01', 'instruction_id': 'I-1'}, 201)
        wires = {}
        for a, b in (('A', 'B'), ('B', 'C'), ('B', 'E'), ('E', 'C')) + tuple(extra):
            receipt = self.post('/boards/P01/wire', {'action': 'connect', 'a': a, 'b': b}, 201)['receipt']
            wires[(a, b)] = receipt['receipt']
        return wires

    def _open(self, pair='A C', status=201):
        return self.post('/boards/P01/dual', {'pair': pair}, status)

    def _report(self, number, seat, path, reading, status=200):
        return self.post(f'/dual/{number}/report',
                         {'seat': seat, 'path': path, 'reading': reading}, status)

    def test_open_blocked_without_two_disjoint_paths(self):
        self._dual_classroom()
        blocked = self._open(status=409)
        self.assertIn('current', blocked)
        self.assertIsNone(blocked['current']['round'])
        # 普通验通照常
        self.assertEqual(self.start()['outcome'], 'active')

    def test_at_open_round_commits_both_paths(self):
        wires = self._dual_classroom(extra=(('A', 'E'),))
        rnd = self._open()
        self.assertEqual(rnd['number'], 'DR-1')
        self.assertEqual(rnd['policy'], 'at_open')
        self.assertEqual(rnd['pair'], ['A', 'C'])
        self.assertEqual(rnd['options'], [[wires[('A', 'B')], wires[('B', 'C')]],
                                          [wires[('A', 'E')], wires[('E', 'C')]]])
        self.assertEqual(rnd['seats']['L']['committed_path'], [wires[('A', 'B')], wires[('B', 'C')]])
        self.assertEqual(rnd['seats']['R']['committed_path'], [wires[('A', 'E')], wires[('E', 'C')]])
        self.assertFalse(rnd['signable'])
        # ABEC 无独立搭档，直接报送也被拒
        self._report('DR-1', 'L',
                     ' '.join([wires[('A', 'B')], wires[('B', 'E')], wires[('E', 'C')]]), 1, 409)

    def test_same_terminal_pair_is_business_conflict(self):
        # 含同端测点 A-A 的施工单：表单可解析、测点已登记，但不满足双路资格 -> 409
        self.post('/catalog/revisions', {
            'model': 'Bridge', 'revision': '3', 'terminals': 'A B C',
            'allowed_edges': 'A B\nB C'}, 201)
        self.post('/catalog/benches', {'bench_id': 'T02', 'board_type': 'Bridge/3'}, 201)
        draft = self.post('/drafts/preview', {
            'board_type': 'Bridge/3', 'class_name': '同端班', 'plan_edges': '', 'measurement_pairs': 'A A'}, 200)
        self.post('/instructions/issue', {'draft_id': draft['draft_id'], 'edition': draft['edition']}, 201)
        self.post('/boards/load', {'bench_id': 'T02', 'board_id': 'P02', 'instruction_id': 'I-1'}, 201)
        blocked = self.post('/boards/P02/dual', {'pair': 'A A'}, 409)
        self.assertIn('不同端子', blocked['error']['message'])
        self.assertIn('current', blocked)
        # 未登记测点仍是 422
        self.post('/boards/P02/dual', {'pair': 'A B C'}, 422)

    def test_round_exclusivity_with_ordinary_measurement(self):
        self._dual_classroom(extra=(('A', 'E'),))
        active = self.start()
        self._open(status=409)  # 普通测项在测时不能开双路轮
        self.post(f"/attempts/{active['number']}/finish", {'reading': '1'}, 200)
        self._open()
        self.start(status=409)  # 轮内不能另开普通验通
        self._open(status=409)  # 同板只办一轮

    def test_report_reclaim_change_and_disconnect_protection(self):
        wires = self._dual_classroom(extra=(('A', 'E'), ('A', 'D'), ('D', 'C')))
        rnd = self._open()
        # 五条合格通路、三种互斥搭档 -> at_report，承诺在报告时发生
        self.assertEqual(rnd['policy'], 'at_report')
        ab, bc = wires[('A', 'B')], wires[('B', 'C')]
        first = self._report('DR-1', 'L', f'{ab} {bc}', 1)
        self.assertEqual(first['report'], {'path': [ab, bc], 'reading': 1})
        self.assertEqual(self._report('DR-1', 'L', f'{ab} {bc}', 1)['report'], first['report'])
        self._report('DR-1', 'L', f'{ab} {bc}', 0, 409)  # 改读值拒绝
        self._report('DR-1', 'L', f"{wires[('A', 'E')]} {wires[('E', 'C')]}", 1, 409)  # 改原路拒绝
        # L 已承诺实接禁拆，且不添拆线原据
        refused = self.post('/boards/P01/wire', {'action': 'disconnect', 'a': 'B', 'b': 'A'}, 409)
        self.assertTrue(any(e['receipt'] == ab for e in refused['current']['actual_edges']))
        count = len(refused['current']['receipts'])
        # R 尚未承诺；拆 A-E 后仍有 AD-DC 可作 L 的独立搭档，故受理且不影响 L
        rewired = self.post('/boards/P01/wire', {'action': 'disconnect', 'a': 'A', 'b': 'E'}, 201)
        detail = self.get('/dual/DR-1')
        self.assertEqual(detail['seats']['L']['report'], first['report'])
        self.assertEqual(len(rewired['receipts']), count + 1)
        self.assertFalse(any(e['receipt'] == wires[('A', 'E')] for e in rewired['actual_edges']))

    def test_full_sign_then_replug_preserves_originals(self):
        wires = self._dual_classroom(extra=(('A', 'E'),))
        self._open()
        self._report('DR-1', 'L', f"{wires[('A', 'B')]} {wires[('B', 'C')]}", 1)
        self.post('/dual/DR-1/sign', {}, 409)  # 只报一席不能签
        self._report('DR-1', 'R', f"{wires[('A', 'E')]} {wires[('E', 'C')]}", 1)
        signed = self.post('/dual/DR-1/sign', {}, 201)
        self.assertEqual(signed['round_number'], 'DR-1')
        self.assertEqual(signed['pair'], ['A', 'C'])
        self.assertEqual([r['seat'] for r in signed['reports']], ['L', 'R'])
        self.assertTrue(signed['number'].startswith('C-'))
        # 复签 200，返回同一件正式签件
        self.assertEqual(self.post('/dual/DR-1/sign', {}, 200), signed)
        # 轮详情显示已签出
        self.assertEqual(self.get('/dual/DR-1')['status'], 'signed')
        entry = self.get('/handover?' + urlencode({'class_name': '双路验通课'}))['certificates'][0]
        self.assertEqual(entry['kind'], 'dual')
        cert = self.get('/certificates/' + entry['number'])
        self.assertEqual(cert['dual']['round_number'], 'DR-1')
        self.assertEqual([r['seat'] for r in cert['dual']['reports']], ['L', 'R'])
        # 同端重插算换件：新原号；签件保全原实接
        ab = wires[('A', 'B')]
        self.post('/boards/P01/wire', {'action': 'disconnect', 'a': 'A', 'b': 'B'}, 201)
        replug = self.post('/boards/P01/wire', {'action': 'connect', 'a': 'B', 'b': 'A'}, 201)
        self.assertNotEqual(replug['receipt']['receipt'], ab)
        self.assertEqual(self.get('/certificates/' + entry['number']), cert)
        # 实接后来拆除仍可复领
        self.assertEqual(self._report('DR-1', 'L', f"{ab} {wires[('B', 'C')]}", 1)['report']['reading'], 1)

    def test_failed_round_releases_and_blocks_sign(self):
        wires = self._dual_classroom(extra=(('A', 'E'),))
        self._open()
        failed = self._report('DR-1', 'L', f"{wires[('A', 'B')]} {wires[('B', 'C')]}", 0)
        self.assertEqual(failed['round']['status'], 'failed')
        self.post('/dual/DR-1/sign', {}, 409)
        self._report('DR-1', 'R', f"{wires[('A', 'E')]} {wires[('E', 'C')]}", 1, 409)
        self.assertEqual(
            self._report('DR-1', 'L', f"{wires[('A', 'B')]} {wires[('B', 'C')]}", 0)['report']['reading'], 0)
        self.assertEqual(self.start()['outcome'], 'active')  # 解保，普通验通恢复

    def test_abandon_round_releases_board(self):
        self._dual_classroom(extra=(('A', 'E'),))
        self._open()
        self.assertEqual(self.post('/dual/DR-1/abandon', {}, 200)['status'], 'abandoned')
        self.post('/dual/DR-1/sign', {}, 409)
        self.post('/dual/DR-1/abandon', {}, 409)
        self.assertEqual(self.start()['outcome'], 'active')

    def test_at_report_policy_and_disjoint_guard(self):
        wires = self._dual_classroom(extra=(('A', 'E'), ('A', 'D'), ('D', 'C')))
        rnd = self._open()
        self.assertEqual(rnd['policy'], 'at_report')
        self.assertTrue(all(rnd['seats'][s]['committed_path'] is None for s in ('L', 'R')))
        self._report('DR-1', 'L', f"{wires[('A', 'B')]} {wires[('B', 'C')]}", 1)
        shared = self._report(
            'DR-1', 'R', f"{wires[('A', 'B')]} {wires[('B', 'E')]} {wires[('E', 'C')]}", 1, 409)
        self.assertIn('共用实接', shared['error']['message'])
        self.post('/boards/P01/wire', {'action': 'disconnect', 'a': 'A', 'b': 'B'}, 409)
        self.post('/boards/P01/wire', {'action': 'disconnect', 'a': 'E', 'b': 'A'}, 201)
        self._report('DR-1', 'R', f"{wires[('A', 'D')]} {wires[('D', 'C')]}", 1)
        certificate = self.post('/dual/DR-1/sign', {}, 201)
        self.assertEqual(certificate['round_number'], 'DR-1')
        self.assertEqual(self.get('/dual/DR-1')['status'], 'signed')

    def test_format_and_unknown_errors(self):
        wires = self._dual_classroom(extra=(('A', 'E'),))
        self.post('/boards/P01/dual', {'pair': 'A'}, 422)
        self.post('/boards/P01/dual', {'pair': 'A B C'}, 422)
        rnd = self._open()
        self._report(rnd['number'], 'X', 'W-1 W-2', 1, 422)
        self._report(rnd['number'], 'L', 'W-1 W-2', 9, 422)
        self._report(rnd['number'], 'L', '', 1, 422)
        self._report(rnd['number'], 'L', 'W-999', 1, 404)  # 未知原号
        # L 开轮承诺 W-1/W-2，改送另一条在用通路被 409 拒绝（非复领）
        self._report(rnd['number'], 'L', f"{wires[('A', 'E')]} {wires[('E', 'C')]}", 1, 409)
        # 已知但已拆除的原接入不能作为通路：B-E 不在两条承诺路内，可拆；拆后报入 -> 409
        self.post('/boards/P01/wire', {'action': 'disconnect', 'a': 'B', 'b': 'E'}, 201)
        removed = wires[('B', 'E')]
        self._report(rnd['number'], 'R', f"{wires[('A', 'B')]} {removed} {wires[('E', 'C')]}", 1, 409)
        self.get('/dual/DR-999', 404)

    def test_round_survives_reopen(self):
        wires = self._dual_classroom(extra=(('A', 'E'),))
        self._open()
        self._report('DR-1', 'L', f"{wires[('A', 'B')]} {wires[('B', 'C')]}", 1)
        self.boot()
        detail = self.get('/dual/DR-1')
        self.assertEqual(detail['status'], 'pending')
        self.assertEqual(detail['seats']['L']['report']['reading'], 1)
        self._report('DR-1', 'R', f"{wires[('A', 'E')]} {wires[('E', 'C')]}", 1)
        self.post('/dual/DR-1/sign', {}, 201)

    def test_html_pages_render(self):
        wires = self._dual_classroom(extra=(('A', 'E'),))
        self.assertIn('冻结测点', self.get('/boards/P01/dual', html=True))
        self._open()
        round_page = self.get('/dual/DR-1', html=True)
        self.assertIn('DR-1', round_page)
        self.assertIn('承诺口径', round_page)
        # 报告控件是可手填的输入框，并以 datalist 给出可核认建议
        self.assertIn('list="path-options-DR-1-L"', round_page)
        self.assertIn('<datalist', round_page)
        self._report('DR-1', 'L', f"{wires[('A', 'B')]} {wires[('B', 'C')]}", 1)
        self.assertIn(wires[('A', 'B')], self.get('/dual/DR-1', html=True))

    def test_hand_typed_path_accepted_when_qualified(self):
        # at_report：网页不局限于下拉项，手填一条合格通路也应受理
        wires = self._dual_classroom(extra=(('A', 'E'), ('A', 'D'), ('D', 'C')))
        rnd = self._open()
        self.assertEqual(rnd['policy'], 'at_report')
        # 直接用原始表单字符串手填 AD-DC（即使它不是页面首选项也可办）
        hand_typed = f"{wires[('A', 'D')]} {wires[('D', 'C')]}"
        accepted = self._report('DR-1', 'L', hand_typed, 1)
        self.assertEqual(accepted['report']['path'], [wires[('A', 'D')], wires[('D', 'C')]])

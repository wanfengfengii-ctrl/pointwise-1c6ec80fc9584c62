import json

from board.loading import get_board_binding
from board.occupancy import get_board_occupant
from board.storage import public_id, record_id
from board.wiring import get_actual_edges
from catalog.terminals import BusinessError
from dual.paths import build_edge_map, qualified_options, validate_walk
from measurement.pairs import require_instruction_pair

DUAL_ROUND_SCHEMA = '''
CREATE TABLE IF NOT EXISTS dual_rounds (
    id INTEGER PRIMARY KEY,
    board_id TEXT NOT NULL REFERENCES boards(board_id),
    instruction_id INTEGER NOT NULL REFERENCES instructions(id),
    a TEXT NOT NULL,
    b TEXT NOT NULL CHECK (a < b),
    policy TEXT NOT NULL CHECK (policy IN ('at_open', 'at_report')),
    status TEXT NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending', 'failed', 'abandoned', 'signed'))
)'''

DUAL_REPORT_SCHEMA = '''
CREATE TABLE IF NOT EXISTS dual_reports (
    round_id INTEGER NOT NULL REFERENCES dual_rounds(id),
    seat TEXT NOT NULL CHECK (seat IN ('L', 'R')),
    committed_path TEXT,
    report_path TEXT,
    reading INTEGER CHECK (reading IN (0, 1)),
    PRIMARY KEY (round_id, seat)
)'''

SEATS = ('L', 'R')
_POLICY_LABELS = {
    'at_open': '开轮一并承诺：开轮即固定两条互不共用实接的通路，两席须按各自承诺办理。',
    'at_report': '随核认逐席承诺：每席报告时才承诺本席通路，两条通路不得共用实接。',
}
_STATUS_LABELS = {'pending': '在办', 'failed': '一席报断', 'abandoned': '教师放弃', 'signed': '已签出'}


def policy_label(policy):
    return _POLICY_LABELS[policy]


def status_label(status):
    return _STATUS_LABELS[status]


def _row(db, number):
    row = db.execute('SELECT * FROM dual_rounds WHERE id=?', (record_id(number, 'DR'),)).fetchone()
    if row is None:
        raise BusinessError(404, '查无双路验通轮。')
    return row


def _seat_rows(db, round_id):
    return {row['seat']: row for row in db.execute(
        'SELECT * FROM dual_reports WHERE round_id=? ORDER BY seat', (round_id,))}


def get_round(db, number):
    row = _row(db, number)
    round_id = row['id']
    actual = get_actual_edges(db, row['board_id'])
    edge_map = build_edge_map(actual)
    options = qualified_options(edge_map, row['a'], row['b'])
    seats = {}
    for seat in SEATS:
        item = _seat_rows(db, round_id)[seat]
        report = None if item['reading'] is None else {
            'path': json.loads(item['report_path']), 'reading': item['reading']}
        seats[seat] = {
            'committed_path': None if item['committed_path'] is None else json.loads(item['committed_path']),
            'report': report,
        }
    reports = [seats[seat]['report'] for seat in SEATS]
    signable = (row['status'] == 'pending' and all(report is not None and report['reading'] == 1
                                                   for report in reports))
    return {
        'number': public_id('DR', round_id),
        'board_id': row['board_id'],
        'instruction_id': public_id('I', row['instruction_id']),
        'pair': [row['a'], row['b']],
        'policy': row['policy'],
        'status': row['status'],
        'signable': signable,
        'seats': seats,
        'options': options,
    }


def get_pending_round(db, board_id):
    row = db.execute('SELECT * FROM dual_rounds WHERE board_id=? AND status=? ORDER BY id',
                     (board_id, 'pending')).fetchone()
    return None if row is None else get_round(db, public_id('DR', row['id']))


def open_dual_round(db, board_id, pair):
    binding = get_board_binding(db, board_id)
    occupant = get_board_occupant(db, board_id)
    if occupant is not None:
        raise BusinessError(409, f'实板由普通测项 {occupant} 独占，轮内不能另开双路验通。')
    pair = require_instruction_pair(db, board_id, pair)
    if pair[0] == pair[1]:
        raise BusinessError(409, '双路验通须选择两个不同端子，同端测点不能开轮。')
    pending = get_pending_round(db, board_id)
    if pending is not None:
        raise BusinessError(409, f'本板已有在办轮 {pending["number"]}，同板只办一轮，结束后才可再开。')
    edge_map = build_edge_map(get_actual_edges(db, board_id))
    options = qualified_options(edge_map, *pair)
    if len(options) < 2:
        raise BusinessError(409, '当前板况找不到两条互不共用实接的合格通路，双路验通暂不能开轮。')
    policy = 'at_open' if len(options) == 2 else 'at_report'
    cursor = db.execute('''
        INSERT INTO dual_rounds (board_id, instruction_id, a, b, policy)
        VALUES (?, ?, ?, ?, ?)
        ''', (board_id, record_id(binding['instruction_id'], 'I'), *pair, policy))
    round_id = cursor.lastrowid
    if policy == 'at_open':
        for seat, path in zip(SEATS, options):
            db.execute('INSERT INTO dual_reports (round_id, seat, committed_path) VALUES (?, ?, ?)',
                       (round_id, seat, json.dumps(path)))
    else:
        for seat in SEATS:
            db.execute('INSERT INTO dual_reports (round_id, seat) VALUES (?, ?)', (round_id, seat))
    return get_round(db, public_id('DR', round_id))


def _guard_rounds(db, board_id, edge_map, pair_to_remove):
    """拆除预检：已承诺须保全；未承诺席须仍有与已承诺路不共用实接的合格通路。"""
    rows = db.execute('SELECT * FROM dual_rounds WHERE board_id=? AND status=?',
                      (board_id, 'pending')).fetchall()
    for row in rows:
        round_id = row['id']
        seats = _seat_rows(db, round_id)
        start, end = row['a'], row['b']
        current = build_edge_map(get_actual_edges(db, board_id), remove_receipt=edge_map[pair_to_remove])
        committed_sets = []
        for seat in SEATS:
            committed = seats[seat]['committed_path']
            if committed is None:
                continue
            committed_path = json.loads(committed)
            if any(receipt not in {w for edge, w in current.items()} for receipt in committed_path):
                raise BusinessError(409, f'在办轮 {public_id("DR", round_id)} 已承诺通路，'
                                         '正式承诺须保全原实接，不能拆除。')
            committed_sets.append(set(committed_path))
        for seat in SEATS:
            if seats[seat]['committed_path'] is not None:
                continue
            options = qualified_options(current, start, end)
            if not any(all(set(option).isdisjoint(committed) for committed in committed_sets)
                       for option in options):
                raise BusinessError(409, f'在办轮 {public_id("DR", round_id)} 的未办席将失去可与已承诺路'
                                         '独立配对的合格通路，须保证双路仍能完成。')


def guard_disconnect(db, board_id, edge):
    pending = db.execute('SELECT 1 FROM dual_rounds WHERE board_id=? AND status=?',
                         (board_id, 'pending')).fetchone()
    if pending is None:
        return
    edge_map = build_edge_map(get_actual_edges(db, board_id))
    if edge not in edge_map:
        return
    _guard_rounds(db, board_id, edge_map, edge)


def report_seat(db, number, seat, tokens, reading):
    if seat not in SEATS:
        raise BusinessError(422, '席次须为 L 或 R。')
    if type(reading) is not int or reading not in (0, 1):
        raise BusinessError(422, '实际读值须为 0（断开）或 1（导通）。')
    if not tokens:
        raise BusinessError(422, '请按行进顺序填写通路实接原号。')
    row = _row(db, number)
    round_id = row['id']
    seats = _seat_rows(db, round_id)
    existing = seats[seat]
    if existing['reading'] is not None:
        original = {'path': json.loads(existing['report_path']), 'reading': existing['reading']}
        if tokens == original['path'] and reading == original['reading']:
            round_detail = get_round(db, number)
            return round_detail, round_detail['seats'][seat]['report'], True
        raise BusinessError(409, '本席已报，只能凭相同通路原号和读值复领，不能改报。')
    if row['status'] != 'pending':
        raise BusinessError(409, '本轮已结束，失败或放弃后不能再接受新席次报告；已报席次仍可同报复领。')
    edge_map = build_edge_map(get_actual_edges(db, row['board_id']))
    validate_walk(db, edge_map, row['a'], row['b'], tokens)
    if row['policy'] == 'at_open':
        committed = json.loads(existing['committed_path'])
        if tokens != committed:
            raise BusinessError(409, '本轮回口径为开轮一并承诺，本席只能核认开轮时承诺的通路。')
    elif reading == 1:
        options = qualified_options(edge_map, row['a'], row['b'])
        if tokens not in options:
            raise BusinessError(409, '该通路没有一条互不共用实接的独立搭档，不能作为双路验通通路。')
        other = seats['R' if seat == 'L' else 'L']
        if other['committed_path'] is not None:
            other_wires = set(json.loads(other['committed_path']))
            if not other_wires.isdisjoint(tokens):
                raise BusinessError(409, '两条通路不得共用实接，请另选独立通路。')
    db.execute('UPDATE dual_reports SET committed_path=?, report_path=?, reading=? WHERE round_id=? AND seat=?',
               (json.dumps(tokens), json.dumps(tokens), reading, round_id, seat))
    if reading == 0:
        db.execute("UPDATE dual_rounds SET status='failed' WHERE id=?", (round_id,))
    round_detail = get_round(db, number)
    return round_detail, round_detail['seats'][seat]['report'], False


def abandon_round(db, number):
    row = _row(db, number)
    if row['status'] != 'pending':
        raise BusinessError(409, '只有在办轮可以放弃。')
    db.execute("UPDATE dual_rounds SET status='abandoned' WHERE id=?", (row['id'],))
    return get_round(db, number)


def sign_round(db, number):
    """签出一件双路签件，返回 (正式签件载荷, 是否首次签出)。复签返回同一签件。"""
    row = _row(db, number)
    round_id = row['id']
    existing = db.execute('SELECT round_snapshot FROM certificates WHERE round_id=?',
                          (round_id,)).fetchone()
    if existing is not None:
        return json.loads(existing['round_snapshot']), False
    if row['status'] != 'pending':
        raise BusinessError(409, '只有两席均报通的在办轮可以签出；报断或放弃的轮次不能签。')
    seats = _seat_rows(db, round_id)
    reports = []
    committed_sets = []
    for seat in SEATS:
        item = seats[seat]
        if item['reading'] is None:
            raise BusinessError(409, '两席均报通后才可签出一件。')
        if item['reading'] != 1:
            raise BusinessError(409, '一席报断即解保且不能签出。')
        path = json.loads(item['report_path'])
        reports.append({'seat': seat, 'path': path, 'reading': item['reading']})
        committed_sets.append(set(path))
    if not committed_sets[0].isdisjoint(committed_sets[1]):
        raise BusinessError(409, '两条通路不得共用实接。')
    payload = {
        'number': None,
        'round_number': public_id('DR', round_id),
        'board_id': row['board_id'],
        'instruction_id': public_id('I', row['instruction_id']),
        'pair': [row['a'], row['b']],
        'reports': reports,
    }
    cursor = db.execute('INSERT INTO certificates (round_id, instruction_id, round_snapshot) VALUES (?, ?, ?)',
                        (round_id, row['instruction_id'], json.dumps(payload, ensure_ascii=False)))
    payload['number'] = public_id('C', cursor.lastrowid)
    db.execute('UPDATE certificates SET round_snapshot=? WHERE id=?',
               (json.dumps(payload, ensure_ascii=False), cursor.lastrowid))
    db.execute("UPDATE dual_rounds SET status='signed' WHERE id=?", (round_id,))
    return payload, True

from board.loading import get_board_binding
from board.occupancy import get_board_occupant
from board.presentation import Page, check_fields, form, h, link, pair_text, select, table
from board.wiring import get_actual_edges
from catalog.terminals import BusinessError
from dual.paths import build_edge_map, qualified_options
from dual.rounds import (abandon_round, get_pending_round, get_round, open_dual_round, policy_label,
                         report_seat, sign_round, status_label)
from measurement.pairs import list_measurement_pairs

_SEAT_LABELS = {'L': '左席 L', 'R': '右席 R'}


def _wire_text(path):
    return ' '.join(path)


def _option_controls(round_detail, number, seat, values):
    # 选项无需穷举：用自由文本输入 + datalist 建议，允许手填另一条符合当前资格的通路
    options = round_detail['options']
    current = values.get('path', '')
    list_id = f'path-options-{number}-{seat}'
    suggestions = ''.join(f'<option value="{h(_wire_text(path))}"></option>' for path in options)
    path_control = (f'<label>通路实接原号（空白分隔，可手填）'
                    f'<input name="path" list="{h(list_id)}" value="{h(current)}" required>'
                    f'<datalist id="{h(list_id)}">{suggestions}</datalist></label>')
    path_control += select('reading', '实际读值', [('1', '导通'), ('0', '断开')], values.get('reading', ''))
    return path_control


def render_dual_board_page(db, board_id, *, values=None):
    values = values or {}
    binding = get_board_binding(db, board_id)
    pairs = list_measurement_pairs(db, board_id)
    occupant = get_board_occupant(db, board_id)
    pending = get_pending_round(db, board_id)
    edge_map = build_edge_map(get_actual_edges(db, board_id))
    instruction_link = link('/instructions/' + binding['instruction_id'], binding['instruction_id'])
    body = (f"<p>{link(f'/boards/{board_id}', '返回实板')} · 班次 {h(binding['class_name'])}"
            f" · 施工单 {instruction_link}</p>")
    body += ('<p>承诺口径整轮固定：当前只有两条互不共用实接的合格通路时开轮一并承诺（at_open）；'
             '存在更多合格通路时随各席核认逐条承诺（at_report）。</p>')
    if occupant:
        occupant_link = link('/attempts/' + occupant, occupant)
        body += (f'<p class="error">实板由普通测项 {occupant_link} 独占，'
                 '普通测项在测时不能开双路轮。</p>')
    if pending is not None:
        pending_link = link('/dual/' + pending['number'], pending['number'])
        body += (f'<p>本板在办轮 {pending_link}，'
                 f"测点 {h(pair_text(pending['pair']))}，同板只办一轮。</p>")
        return Page(f'实板 {board_id} 双路验通', body,
                    {'binding': binding, 'pairs': pairs, 'occupant': occupant, 'round': pending}, 200)
    checks = []
    eligible_choices = []
    for pair in pairs:
        options = qualified_options(edge_map, *pair)
        reason = ('可开轮，存在两条互不共用实接的合格通路。' if len(options) >= 2
                  else '挡办：当前板况凑不出两条互不共用实接的合格通路。')
        if pair[0] == pair[1]:
            reason = '挡办：双路验通须使用两个不同端子。'
        checks.append((h(pair_text(pair)), h(str(len(options))), reason))
        if pair[0] != pair[1] and len(options) >= 2:
            eligible_choices.append((' '.join(pair), pair_text(pair)))
    body += '<h2>冻结测点与挡办原因</h2>'
    body += table(('测点', '可核认通路数', '办理结论'), checks)
    if eligible_choices and not occupant:
        controls = select('pair', '冻结测点（不同端子）', eligible_choices, values.get('pair', ''))
        body += '<h2>开双路验通轮</h2>' + form(f'/boards/{board_id}/dual', controls, '独占开轮')
    else:
        body += '<p>当前没有可开轮的测点，请先调整实接或等待普通测项收测。</p>'
    return Page(f'实板 {board_id} 双路验通', body,
                {'binding': binding, 'pairs': pairs, 'occupant': occupant, 'round': None}, 200)


def render_dual_round(db, number, *, values=None):
    values = values or {}
    detail = get_round(db, number)
    board_id = detail['board_id']
    body = (f"<p>{link(f'/boards/{board_id}/dual', '返回本板双路验通')} · 实板 {h(board_id)}</p>"
            f"<dl><dt>轮号</dt><dd>{h(detail['number'])}</dd>"
            f"<dt>冻结测点</dt><dd>{h(pair_text(detail['pair']))}（按施工单端子顺序，报路从首端走向末端）</dd>"
            f"<dt>承诺口径</dt><dd>{h(policy_label(detail['policy']))}</dd>"
            f"<dt>轮状态</dt><dd>{h(status_label(detail['status']))}</dd>"
            f"<dt>可否签出</dt><dd>{'可签' if detail['signable'] else '暂不可签'}</dd></dl>")
    body += '<h2>当前可核认通路（选项无需穷举，也可手填另一条合格通路）</h2>'
    body += table(('序号', '有序实接原号'), (
        (h(index), h(_wire_text(path))) for index, path in enumerate(detail['options'], 1)),
        empty='当前无合格通路。')
    body += '<h2>两席办理</h2>'
    for seat in ('L', 'R'):
        seat_data = detail['seats'][seat]
        body += f'<h3>{h(_SEAT_LABELS[seat])}</h3>'
        if seat_data['committed_path'] is not None:
            body += f"<p>已承诺通路：{h(_wire_text(seat_data['committed_path']))}</p>"
        else:
            body += '<p>尚未承诺。</p>'
        if seat_data['report'] is not None:
            report = seat_data['report']
            body += (f"<p>原报告：通路 {h(_wire_text(report['path']))} · 读值 "
                     f"{h('导通' if report['reading'] == 1 else '断开')}（可凭相同序列与读值同报复领）</p>")
        elif detail['status'] == 'pending':
            seat_values = values.get(seat, {})
            controls = _option_controls(detail, number, seat, seat_values)
            body += form(f'/dual/{number}/report', controls, f'{_SEAT_LABELS[seat]} 报告',
                         hidden={'seat': seat})
    if detail['status'] == 'pending':
        body += '<h2>轮次操作</h2>'
        if detail['signable']:
            body += form(f'/dual/{number}/sign', '', '两席报通，签出一件')
        body += form(f'/dual/{number}/abandon', '', '教师放弃本轮')
    else:
        body += f'<p>轮次已结束（{h(status_label(detail["status"]))}），实板恢复普通办理。</p>'
    return Page(f'双路验通轮 {number}', body, detail)


def handle_dual_open(db, board_id, values):
    check_fields(values, ('pair',))
    detail = open_dual_round(db, board_id, values['pair'].split())
    return Page('双路验通轮已开', '', detail, 201, f"/dual/{detail['number']}")


def handle_dual_report(db, number, values):
    check_fields(values, ('seat', 'path', 'reading'))
    if values['reading'] not in ('0', '1'):
        raise BusinessError(422, '实际读值须为 0（断开）或 1（导通）。')
    detail, report, reclaimed = report_seat(db, number, values['seat'], values['path'].split(),
                                            int(values['reading']))
    data = {'round': detail, 'report': report}
    return Page('报告已受理' if not reclaimed else '同报复领成功', '', data,
                200, f'/dual/{number}')


def handle_dual_abandon(db, number, values):
    check_fields(values, ())
    detail = abandon_round(db, number)
    return Page('已放弃双路轮', '', detail, 200, f'/dual/{number}')


def handle_dual_sign(db, number, values):
    check_fields(values, ())
    certificate, created = sign_round(db, number)
    return Page('双路签件', '', certificate, 201 if created else 200,
                '/certificates/' + certificate['number'])

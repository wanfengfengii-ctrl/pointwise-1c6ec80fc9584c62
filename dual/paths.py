from collections import defaultdict

from board.receipts import get_wire_receipt
from board.storage import record_id
from catalog.terminals import BusinessError


def build_edge_map(actual_edges, *, remove_receipt=None):
    """映射当前在用实接：规范边 (a, b) -> 接入原号 W。"""
    edge_map = {}
    for edge in actual_edges:
        receipt = edge['receipt']
        if receipt == remove_receipt:
            continue
        edge_map[tuple(edge['pair'])] = receipt
    return edge_map


def _adjacency(edge_map):
    neighbors = defaultdict(list)
    for (a, b), receipt in edge_map.items():
        neighbors[a].append((b, receipt))
        neighbors[b].append((a, receipt))
    for node in neighbors:
        neighbors[node].sort(key=lambda item: (item[0], record_id(item[1], 'W')))
    return neighbors


def enumerate_simple_paths(edge_map, start, end):
    """枚举 start 到 end 的全部简单通路，每条为按行进顺序的 W 原号元组。"""
    neighbors = _adjacency(edge_map)
    found = []

    def walk(node, visited, receipts):
        if node == end:
            found.append(tuple(receipts))
            return
        for nxt, receipt in neighbors.get(node, ()):
            if nxt not in visited:
                visited.add(nxt)
                receipts.append(receipt)
                walk(nxt, visited, receipts)
                receipts.pop()
                visited.remove(nxt)

    walk(start, {start}, [])
    return sorted(found, key=lambda path: tuple(record_id(receipt, 'W') for receipt in path))


def qualified_options(edge_map, start, end):
    """可核认通路：自身是简单通路，且至少有一条与之不共用任何实接的搭档。"""
    paths = enumerate_simple_paths(edge_map, start, end)
    options = []
    for path in paths:
        wires = set(path)
        if any(wires.isdisjoint(other) for other in paths if other != path):
            options.append(list(path))
    return options


def validate_walk(db, edge_map, start, end, receipts):
    """按提交的 W 序列逐段走查，unknown 原号 404，失格原号或断点 409。"""
    if len(receipts) != len(set(receipts)):
        raise BusinessError(409, '同一条实接不能在通路中重复使用。')
    by_receipt = {receipt: edge for edge, receipt in edge_map.items()}
    node = start
    seen = {start}
    for receipt in receipts:
        get_wire_receipt(db, receipt)  # 未知或格式不符的原号返回 404
        edge = by_receipt.get(receipt)
        if edge is None:
            raise BusinessError(409, f'实接 {receipt} 不是本板当前在用实接，不能纳入本轮通路。')
        if node not in edge:
            raise BusinessError(409, f'实接 {receipt} 与行进到的端子 {node} 不相接。')
        nxt = edge[1] if edge[0] == node else edge[0]
        if nxt in seen:
            raise BusinessError(409, '通路沿路不能重复经过端子。')
        seen.add(nxt)
        node = nxt
    if node != end:
        raise BusinessError(409, f'该通路止于端子 {node}，未到达测点末端 {end}。')

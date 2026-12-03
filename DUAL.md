# 双路验通办理约定

从实板页进入双路验通。测点沿用冻结施工单，以不同端子为两端。两条通路可以在端子会合，各自沿路不能重复经过端子。每段以接入时取得的 W 原号辨认。整轮采用一种网页已明示的承诺口径。两席报通后，通路仍受保护，直到签出或放弃。普通测项在测时也不能开双路轮。

## 表单与查询

表单及 `Accept: application/json` 沿用 README 的约定。下表中的状态码指 JSON 响应。网页可从实板页进入本板的在办轮，按原号也可直接打开已办轮。

| 方法和路径 | 办理与读回 |
| --- | --- |
| `GET /boards/<board>/dual` | 显示冻结测点、当前在办轮或挡办原因 |
| `POST /boards/<board>/dual` | `pair` 填空白分隔的两个端子。开轮返回 201 和轮详情 |
| `GET /dual/<number>` | 读本轮承诺、两席报告、可核认通路及签出资格 |
| `POST /dual/<number>/report` | `seat` 为 `L` 或 `R`，`path` 为按行进顺序填的空白分隔 W 原号，`reading` 填 `0` 或 `1`。首次受理与同报复领均返回 200，含本席原 `report` 及当前 `round` |
| `POST /dual/<number>/abandon` | 无字段，放弃未签的在办轮。成功返回 200 和轮详情 |
| `POST /dual/<number>/sign` | 无字段，首次签出返回 201，复签返回 200，均返回正式签件 |

轮详情含 `number`、`board_id`、`instruction_id`、`pair`、`policy`、`status`、`signable` 和 `seats`。`pair` 按原施工单端子顺序读回，报路从该对的首端走向末端。`policy` 为 `at_open`（开轮一并承诺）或 `at_report`（随核认逐席承诺）。`status` 为 `pending`、`failed`、`abandoned` 或 `signed`。`seats` 按 `L`、`R` 查席，`committed_path` 为已承诺的 W 序列或 `null`，`report` 为含 `path` 和整数 `reading` 的原报告或 `null`。`options` 给出当前可核认的通路，JSON 中每条是一列有序 W 原号。可办席展示可用通路供选择，也可在网页填报另一条符合当前资格的通路；选项无需穷举。

实接拆仍用 `/boards/<board>/wire`。失格表单返回 409，原因在网页及 JSON 的 `error.message`，能查到办理对象时回显 `current`。格式错误返回 422，未知原号返回 404。已知的他板实接、已经拆除的原接入和拆除原号均不能作为该轮通路，报入返回 409。已办席可以凭相同 W 序列和读值复领原报告，轮已结束或实接后来拆除时仍可复领。失败或放弃后不能接受尚未报过的席次报告。

双路签件含 `number`、`round_number`、`board_id`、`instruction_id`、`pair` 和 `reports`。按席列出两份原报告及各自的 W 序列。原签件入口 `/certificates/<number>` 可查签件；在 `/handover?class_name=…` 的原班次可找到本件。旧签件保持原回读格式。

## 课堂场景

在空教室中，`samples/dual_paths.json` 建立 Bridge/2、T01、I-1 和 P01，登记 AB、BC、BE、EC 四笔原实接。可用原表单逐笔提交，也可对已启动的空教室运行 `python3 -B rehearse.py --url http://127.0.0.1:8000 --actions samples/dual_paths.json`。端口使用启动时的实际端口。运行清单使用 `kind` 为 `web`，`start` 从 `POINTWISE_HOST` 和 `POINTWISE_PORT` 接收本地入口，`/` 为就绪页。`verify` 和 `demo` 分别运行原回归和实际普通课演示。

- 此时 A–C 可以普通验通，双路开轮须返回 409。补接 AE 后可开轮。A–B–E–C 虽导通，却没有一条独立搭档，因此不能作为可核认选项，直接送同一路也须拒绝。
- AB–BC 已核认，另一席尚未报告时，可接入 AD、DC。此时拆 AB 须拒绝，原接线单不添拆线。再申请拆 AE。若 AE–EC 已是另一席承诺，原路应继续可办且这次拆除被拒；若尚未承诺，拆除应受理，另一席仍可核认 AD–DC。
- 用两个合格原路办理。只报一席即签出应失败。重开服务后可在原轮继续，第二席报通后签出。凭一席同报复领，改动读值或原路则拒绝。签出后拆下原路的一根线并同端重插，班末及原签件仍能查到原施工单、两席读值和原实接号。另开轮核对一席报断和教师放弃，两者均不给签件且恢复普通办理。

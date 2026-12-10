# HTTP 字段

启动前设置 CATALOG_VIEWER_TOKEN、CATALOG_EDITOR_TOKEN 和 CATALOG_PUBLISHER_TOKEN，三个值须各不相同且至少 24 字符。
通过 Authorization: Bearer … 传递凭据。服务监听回环地址时，可直接从同机调用。各角色可用 CATALOG_<ROLE>_ACTOR 绑定稳定业务账号。

| 方法 | 路径 | 输入或作用 |
|---|---|---|
| GET | /healthz | 运行时版本、SQLite 日志模式和当前发布 |
| GET | /v1/profile | 项目场景、查询样例和操作名称 |
| POST | /v1/search | query 对象和可选 observe 布尔值，记录曝光后返回 impression_id |
| POST | /v1/feedback | impression_id、item_id、event |
| GET | /v1/deltas | after、ceiling、limit、可选 generation；游标页只含变更元数据，并带所报版次 roster.count 与每行 on_roster 判定 |
| GET | /v1/gate/page | 门岗翻页核名：after、generation、limit（默认 25）、source=roster/changes |
| GET | /v1/gate/roster | 取某版班册的整册结果（generation 缺省为当前生效版），含全部队伍与候补清单 |
| GET | /v1/gate/manifest | trip_id 车次整册放行结果：所绑版次每队的领证/占名额状态 |
| GET | /v1/gate/overview | 门岗台当前版次、整册计数与各车次进度 |
| POST | /v1/gate/trips | trip_id（或 bus_id）、可选 generation；为一趟车绑定唯一班册版次，重开幂等 |
| POST | /v1/gate/passes | trip_id、team_id、gate_id；按车次所绑版次发乘车证，同 (车次,队) 重放不重复占名额 |
| POST | /v1/gate/verify | trip_id、after、limit、gate_id；取一页 25 队并逐队核名占名额的原子操作，重试同一页安全 |
| POST | /v1/gate/run | 按 trip_id 遍历整车版次并发证，或按 generation 只读查完整册 |
| POST | /v1/gate | 统一入口，body 的 action 取 page/roster/manifest/overview/open/pass/verify/run/close |
| GET | /v1/releases | 版本、策略摘要和草稿状态 |
| POST | /v1/preview | revision、可选 examples 数组 |
| POST | /v1/ingest | 一个或多个具备 id 和单调 sequence 的 events |
| POST | /v1/stage | policy 对象 |
| POST | /v1/publish | revision、expected_generation、可选校验字段 |
| POST | /v1/rollback | expected_generation、target_generation |
| POST | /v1/operate | command、payload、expected_generation |
| GET | /v1/audit | after |
| GET | /v1/measurements | generation |

变更请求需指定 Idempotency-Key。同账号使用相同键重放内容会读回原结果。换内容须换键。
门岗的车次与乘车证另以 trip_id、(trip_id, team_id) 为天然幂等键：取页中断后用同一游标重试，或四个门岗并发处理同一页，同一队都只占用一个领证名额；同一车次只能绑定一个班册版次，给版外候补队发证返回 400。
输入错误、未授权、版本冲突分别返回 400、401/403、409。错误响应带 error 和 message。

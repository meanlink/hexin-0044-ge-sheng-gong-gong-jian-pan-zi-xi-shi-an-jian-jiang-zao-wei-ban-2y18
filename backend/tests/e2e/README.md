# 端到端测试：同排两桌成对预约

四个场景均通过 HTTP 打真实运行中的 API，不 mock 数据库：

| 脚本 | 覆盖内容 |
|---|---|
| `scenario_a_happy_path.py` | 两桌九点采样→评分、最小化较响后排的配对规划、幂等重试不重复占板、独立复测联签 |
| `scenario_b_concurrency.py` | 异排拒绝、同 survey 拒绝、先占者为准、并发下仅一对成功、失败零占用 |
| `scenario_c_verify.py` | 任一桌不过门槛两块一起退回、点升 >1 dB 规则、退回后围板回架、复测后联签 |
| `scenario_d_edges.py` | 管理员自见证拦截、凑不齐两块时零占用、404/422/角色权限、幂等键冲突 |

## 运行

```sh
# 任选一个可达的 API 基址（容器默认网关 18473，本地直连 API 用 19473）
export HEXIN_BASE_URL=http://127.0.0.1:19473
# scenario_d 直连数据库构造“凑不齐两块”的隔离场景，需要后端同款环境变量
export DATABASE_URL=postgresql://hexin@127.0.0.1:17973/hexin
python3 scenario_a_happy_path.py
```

每个场景会改写桌位/围板占用状态，重复运行前需把数据库重置回干净的迁移+种子状态。
独立见证检查使用第二个管理员账户 `admin2`（密码 `admin2-hexin-demo`），需与
`admin/operator/viewer` 一并创建。

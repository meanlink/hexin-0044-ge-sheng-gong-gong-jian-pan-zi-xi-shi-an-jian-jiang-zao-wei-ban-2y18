# 格声 · 公共键盘自习室按键降噪围板摆位

柏津共享自习室的志愿排班组维护四排键盘桌。过去把围板效用只记一个响度值，容易忽略后排局部变响。顾及实际键区宽度时又可能挡住桌尾风口，围板试摆失败后出现库存占用未复位。格声把九点合成声学盘点、围板角度、风口和可接受的独立复测串到同一桌号。

## 启动

```sh
cp .env.example .env
docker compose up -d --build --wait
curl -fsS http://127.0.0.1:18473/health
docker compose exec -T backend python -m scripts.seed_demo
```

网关 18473，API 19473，数据库 17973，均绑定本机。接口说明用 `/openapi.json`。向 `POST /auth/login` 提交用户名和密码，后续请求使用 JWT。

| 账户 | 演示密码 | 角色 |
|---|---|---|
| admin | admin-hexin-demo | 建桌、独立实测确认 |
| operator | operator-hexin-demo | 九点采样、计算角度、预约围板 |
| viewer | viewer-hexin-demo | 查工位、模型和围板库存 |

## 09:15 东墙七号桌

1. 查 `/desks/R-E07`，键区宽 310 mm，桌后余量 130 mm。
2. 用 `POST /desks/R-E07/noise-surveys` 登记九点，后排模拟为 61、63、62 dBA。
3. 用 `POST /surveys/{id}/rank-screens` 排出三个角度。读取任务和 `/screen-options`。
4. 深围板 FELT-M 即使直放也会侵入规定的后部余量，不能预约。
5. 低围板的第一次实际后排复测不达下降要求，退回货架。改用 FELT-H 的 30° 角位。
6. 主管用 `POST /installations/{id}/verify` 填同位置三排复测。后排功率均值下降至少 3 dB 且任一点上升不超过 1 dB 时签位。

标准化后以 RBF 核岭回归估计后排衰减。种子有 36 条对照试装，特征为键区宽、围板高和角度。现场验收按后排三个点的能量平均进行。展示采用合成测量。状态与角度定义在 `backend/migrations` 和 `backend/domain`。五服务为 Nginx、FastAPI、worker、PostgreSQL 与 Redis。可仅启 db 和 redis 后安装 requirements，在 backend 中运行 `uvicorn main:app` 与 `python -m core.queue_worker`。端口、JWT、是否 seed 见 `.env.example`。MIT License。

## 同排两桌成对预约

同一排的两张桌要一起开放，各自单独挑围板会抢到同一块库存。成对流程把两桌作为一个原子单元处理：

1. 两桌各自完成九点采样与 `rank-screens`，且必须由同一测量人登记、处于 `scored`、属同一房间（排）。
2. `POST /paired-reservations` 提交两桌 survey 与客户端幂等键。服务端在两桌**键区覆盖与后部风口余量都合规**的候选中，强制选用**两块不同且当前空闲**的围板及角度，按试装样本的预测降幅，把两桌试摆后**较响的后排预测值压到最低**（min-max，并列时再比两桌残余响度之和）。
3. 单事务按 survey 编号顺序加行锁、再锁两块围板：先占者为准；任一块已被单桌或另一对预约占用，则整对回滚，两块都不占。
4. 回执丢失时用同一幂等键重试，返回原配对且绝不重复占板；同键换两桌会被拒绝。
5. 主管（非测量人）调 `POST /paired-reservations/{id}/verify` 同时填两桌复测九点。两桌各自按原门槛（后排能量均值降幅 ≥ 3 dB 且任一点上升 ≤ 1 dB）独立判定，**任一不过则两块围板一起退回货架**、两桌 survey 回到 `scored`；都过才一起签位。
6. `GET /paired-reservations/{id}` 可查配对、每桌选型与角度、预测/实测降幅、各自是否过门槛及联签状态。

端到端场景见 `backend/tests/e2e/`（48 项断言覆盖规划、原子并发、幂等、联签退回与权限）。

---
id: F_20261208_2012_model-duplicate-and-install-all
title: 模型设置支持复制模型与按自定义地址批量安装
type: F
author: ehenry7
author_email: ehenry7@github.com
modules:
  - jiuwenswarm/channels/web/frontend
  - jiuwenswarm/common/config_panel
  - jiuwenswarm/extensions/model_setup
files:
  - jiuwenswarm/channels/web/frontend/src/features/settings/modules/models/ModelsSettings.tsx
  - jiuwenswarm/channels/web/frontend/src/features/settings/modules/models/InstallModelsDialog.tsx
  - jiuwenswarm/channels/web/frontend/src/features/settings/modules/models/InstallModelsDialog.css
  - jiuwenswarm/channels/web/frontend/src/features/settings/modules/models/modelDuplication.ts
  - jiuwenswarm/channels/web/frontend/src/features/settings/modules/models/remoteModelInstall.ts
  - jiuwenswarm/channels/web/frontend/src/assets/settings/actions/duplicate.svg
  - jiuwenswarm/channels/web/frontend/src/assets/settings/index.ts
  - jiuwenswarm/channels/web/frontend/src/features/settings/SettingsPage.css
  - jiuwenswarm/channels/web/frontend/src/i18n/locales/en.json
  - jiuwenswarm/channels/web/frontend/src/i18n/locales/zh.json
  - jiuwenswarm/channels/web/frontend/package.json
  - jiuwenswarm/channels/web/frontend/tests/modelDuplicateInstall.test.mjs
  - jiuwenswarm/common/config_panel/remote_model_catalog.py
  - jiuwenswarm/extensions/model_setup/extension.py
  - jiuwenswarm/extensions/model_setup/extension.yaml
  - tests/unit_tests/test_remote_model_catalog.py
  - tests/unit_tests/test_model_setup_extension.py
designs: []
design_note: 直接需求落地，未新建 D 编号；两条特性均为 Web 设置页「模型」域的增量能力，复用既有 models.upsert 保存链路。
---

# 模型设置支持复制模型与按自定义地址批量安装

## 实施与决策

Web 设置页「模型 → 自定义模型」新增两个能力：

1. **复制模型**：模型卡片在测试/编辑之间新增复制按钮。点击后经既有
   `models.get`（`include_api_key=True`）拉取完整配置，复制全部字段
   （模型名、地址、密钥、协议、供应商预设、上下文窗口、输出上限、推理档位、
   超时、温度、kv_cache 扩展），仅将展示名改为「原名称 (copy)」后通过既有
   `models.upsert` 以新条目保存（无 `model_id` 即追加）。
   - 展示名唯一性：`modelDuplication.nextDuplicateDisplayName` 先取
     「原名称 (copy)」，被占用时按 `(copy 2)`、`(copy 3)` 递增；基名按
     100 字符展示名上限截断以保证后缀完整。
   - 副本不继承 `is_default`（复制默认模型不应抢走默认标记，后端亦会
     互斥处理）。
   - 决策：复制走前端既有 `models.get + models.upsert`，不新增后端 RPC。
     网关（agent-gateway 外部固定版本）按方法名白名单代理 `models.*`，
     新 RPC 名无法穿透网关；而 `models.get` 对用户自配模型本来就回传
     密钥（登录/AgentOS 只读模型被 UI 过滤，不出现复制按钮），
     因此该路径已覆盖全部可编辑模型。
   - 限制：`custom_headers` 为 write-only，`models.get` 不回传，副本不携带
     （与编辑对话框一致的数据边界）；依赖 OpenCode Go 会话头注入的模型
     复制后需手动补齐。

2. **按自定义地址批量安装**：区块标题处新增「批量添加模型」
   （Add Multiple Models...）按钮，弹窗内输入 Base URL + API Key，经新增
   Web RPC `models.remote_list` 拉取该地址暴露的全部模型，勾选（默认全选）
   并可在结果列表中逐行修改展示名称后，逐个以自定义 OpenAI 模型
   （`client_provider=OpenAI`、原样 model_name、该地址与密钥、输出上限
   「模型默认」、非默认）逐条 `models.upsert` 保存，并显示
   「正在添加 x/y」进度；完成后一次性刷新列表。
   - 展示名可编辑：每行展示名默认取自动去重后的 plan 名称（`nameDrafts`
     仅对新发现的行做种子，重搜索/部分失败重算不覆盖用户修改）；
     `remoteModelInstall.findRemoteDisplayNameConflict` 按空值、超 100 字符、
     与其他勾选行或既有可编辑目录重名三类校验，失败行红框 + 行内错误文案
     （复用编辑对话框的 aliasRequired/aliasTooLong/aliasConflict 文案），
     存在校验冲突时禁用确认按钮；保存时以编辑后的名称（trim）作为 alias。
   - 后端拉取：`common/config_panel/remote_model_catalog.py` 纯函数实现。
     先请求 `<base>/models`，404 且 base 不含 `/v1` 时补试 `<base>/v1/models`；
     Bearer 认证仅在填写密钥时携带；解析兼容 `{"data": [...]}`、
     `{"models": [...]}` 与裸数组，条目取 `id`/`name`/`model`/`slug`，
     保序去重，上限 500 个。错误分类为
     `INVALID_BASE_URL / NETWORK_ERROR / AUTH_FAILED(401/403) /
     RATE_LIMITED(429) / HTTP_ERROR / INVALID_RESPONSE / EMPTY_CATALOG /
     TOO_MANY_MODELS`，报文从不回显密钥与端点。
   - RPC 注册：新增应用扩展 `extensions/model_setup`（与 rea-setup、
     video-duplex 同机制），`bind_web_channel` 以 `local_only=True` 注册
     `models.remote_list`，网关进程内 `asyncio.to_thread` 执行拉取，
     避免阻塞事件循环。选扩展机制而非 ConfigAdapter 注册，原因同上：
     网关对未知方法名直接拒绝。
   - 已装判定：`remoteModelInstall.buildRemoteModelPlans` 按
     `model_name + api_base` 组合判定「已添加」，列表中禁用勾选并打标；
     仅展示名冲突而端点不同的模型自动以 `(2)` 后缀获得唯一展示名。
     已安装行不参与唯一化，保持端点原始名称展示。
   - 部分失败：逐条保存中任一失败即停止并回抛；弹窗展示「失败前已添加
     x/y 个模型：原因」。父组件在异常路径同样刷新一次 `models.list`，
     弹窗的 plans 由「原始端点返回 × 最新目录」实时推导，已落库行自动
     翻转为「已添加」且不可再选，避免重试时产生重复条目。
   - 批量保存走 `saveQueue.enqueue(..., successFeedback=false)` 串行化，
     不触发页面级 saving 状态闪烁，仅结束 toast 汇总。

## 验证

- `uv run pytest tests/unit_tests/test_remote_model_catalog.py tests/unit_tests/test_model_setup_extension.py`
  （15 用例，全部通过）：覆盖 URL 规整、各响应形态解析、404 补试 `/v1`、
  401/403/429/5xx 映射、网络与非 JSON 失败、密钥不回显、RPC 参数校验、
  错误码透传与意外异常包装。
- `npm run test:settings-panel`（新增
  `tests/modelDuplicateInstall.test.mjs` 11 用例并入既有脚本）：纯函数
  （复制展示名、去默认、批量计划、端点条目）与源码形态断言（复制按钮
  testid、`models.get/upsert` 路径、`models.remote_list`、顺序逐条保存、
  弹窗 testid、图标注册、双语文案）全部通过。套件内 2 个失败
  （`registry definition preserves module order`、
  `shared Settings extension model remains product-neutral`）为
  分支既有失败，与本次改动无关（所涉文件未修改）。
- `npx tsc --noEmit`：本次改动文件无类型错误；环境内 antd/oidc-client-ts
  缺装导致的既有报错不在本次范围。

## 遗留与备注

- 网关侧 `vendors.fetch_models`（按供应商预设拉取）在外部 agent-gateway
  仓内，本次不动；自定义地址拉取由本仓扩展承载。
- `custom_headers` 副本不携带（write-only 数据边界），如需完整克隆需在
  后端提供复制语义的专用 RPC 并穿透网关，另行立项。
- 企业版多用户下 `models.remote_list` 与单用户共享同一插件注册，
  参数自带端点与密钥，不读用户配置，行为一致。

# 变更记录（contracts/changes）

公共合同（类型语义、字段、行为口径）的任何改动必须先记在这里再动代码。
编号规则：D = 预先批准的工程变更（acceptance.md §4）；C = 执行期修正（带证据）。

## 预先批准的工程变更

D01–D08 见 [acceptance.md §4](../docs/refactor-v2/acceptance.md)。本文件不重复正文，只记执行状态：

| ID | 状态 |
|---|---|
| D01 presence 显式一次 | 规划冻结，未实现 |
| D02 焦点/新鲜度/未知统一门禁 | 规划冻结，未实现 |
| D03 运行锁 + 日标记后才建设备 | 规划冻结，未实现 |
| D04 不可变工件/原子状态 | 规划冻结，未实现 |
| D05 offline 能力隔离 | 规划冻结，未实现 |
| D06 新 TOML 严格校验 | 规划冻结，未实现 |
| D07 通知严谨成功判定 | 规划冻结，未实现 |
| D08 懒执行/同帧共享/后端切换 | 规划冻结，未实现 |

## 执行期修正（C 系）

### C01 2026-11-06 — T00 桩 curl 接受组合短开关
- 证据：首跑 720 矩阵 42/47 红，`桩严格违规:curl: 未知开关 -sk`；pdd.sh:1478 实际调用
  `curl -sk -m 15 -G …`。
- 修正：sandbox/bin/curl 增补 `-sk` 等组合形式白名单。用例语义零改动。

### C02 2026-11-06 — T00 分类器 shafile 参数误当 JSON 文本
- 证据：`json.loads(a.shafile)` 把路径当 JSON 解析，`Expecting value: line 1 column 1`；
  自检 8 向量覆盖不到真跑的 classify 路径。
- 修正：改为 `json.load(open(a.shafile, encoding="utf-8"))`。

### C03 2026-11-06 — T00 铺装丢 PIL 目录层级
- 证据：staged `pylib/PIL/` 变空命名空间包，`cannot import name 'Image' from 'PIL'
  (unknown location)`；`basename` 把 PIL/*.py 平铺进 pylib/ 根。
- 修正：staging 按 `pylib/PIL/$(basename)` 落位；selftest 单独复制。

### C04 2026-11-06 — domain 类型自洽（ComponentStatus 枚举）
- 证据：test_capture_json_roundtrip 首版用字符串与枚举校验冲突。
- 修正：component_statuses 定死 ComponentStatus 枚举；JSON 序列化转字符串、反序列化转回。

### C05 2026-11-06 — 桩 adb/window·devices 分支改单次写入（SIGPIPE 竞态）
- 证据：locked 用例稳定 rc=5（应 3）。探针 v14 在 keyguard_up 原位捕获到管道 rc=**141**
  （SIGPIPE）：pdd.sh `set -o pipefail` + `grep -q` 第一行命中即退，桩 window 分支两次
  printf 之间夹着内部 grep，时序变化时 tr/桩被 SIGPIPE 打死 → 「已匹配」被判「未匹配」。
  独立复测同管道 270/270 rc=0——纯竞态，负载相关。
- 修正：桩 devices/window 分支改为变量累积 + 单次 `printf '%b'`。输出内容逐字节不变，
  用例语义零改动。首次跑出的 42 红另含 C01（-sk）叠加。
- 残留：**pdd.sh 生产脚本里 `keyguard_up`（真机 dumpsys 输出巨大，几乎必然 SIGPIPE）与
  `device_online` 同模式**——锁屏检测在真机上本就不可靠，属真实潜伏缺陷，登记为 B09；
  新程序按合同用 Reading 状态机替代管道布尔，legacy 冻结不改。

### C07 2026-11-06 — sbx.sh 注入注释吞掉 case 命令（47×127 假红，lead 自己引入）
- 证据：抬用例预算时把注释插进 `logs=$(… env -i … \ <注释> …)` 续行中间；bash 里注释
  吞掉续行余下部分，`env -i` 没收到命令只打印环境，下一行 `"${_envs[@]}"` 首词被当
  命令执行 → 全部用例 rc=127（out.log 开头是环境列表 + `SBX_COUNT_FILE=…: No such
  file or directory`）。两次全套 47×47 假红同因。
- 修正：注释移出续行；原有「孤儿进程并发」假设更正为误案（见 integration-log §7）。
- 教训：`$()` 续行中间严禁插注释；runner 的 `bash -n` 查不出这种语义错误，
  门禁的 infra 自检要加「out.log 不应以环境列表开头」这类形状检查（T15）。

### C06 2026-11-06 — runner 的 ONLY 传参方式修正
- 证据：`--only locked` 报 127 `ONLY=locked: command not found`；`${ONLY:+ONLY=$ONLY}`
  的展开结果不会被 bash 重新识别为赋值前缀，ONLY 非空时成为命令名。全量跑（ONLY 空）
  不触发，故此前未暴露。
- 修正：改为显式 `export SBX_IN/SBX_ROOT/SBX_SIZE` + `[ -n "$ONLY" ] && export ONLY`。

### C08 2026-12-02 — 生产 bag_pill 改显式批准常量（去掉永远失败的 profile 读取）
- 证据：部署 site `/home/user/pddcheck-staging/releases/0.1.60/site/` 下没有
  `profiles/pdd/v1/profile.toml`，`Path(__file__).parents[2]/profiles/...` 在 wheel 布局下
  指向 site 根（已实测 exists=False）；`scripts/build_wheel.py:_files` 只打包
  `src/pddcheck/**/*.py`，profile TOML 从来不进 wheel → `app.py` 那个 try 生产每次抛异常、
  静默回退。仓库 profile 的 `pill_channel=(0.472,0.375,0.75,0.4375)` 与 fallback 同值。
- 修正：模块级 `BAG_PILL_APPROVED` 明确写死批准值，`_cmd_run` 直接用；生产行为逐字不变。
  测试 `test_production_bag_pill_matches_approved_value` 钉住常量与 profile 同值，
  `test_approved_profile_takes_precedence` 改成只测配置层覆盖语义（不再冒充 CLI 逻辑）。

### C09 2026-12-02 — notify 失败诊断进 run.log（D07 漏迁）
- 证据：11-25 10:00 rc5 的 run.log 只有 `notify: network_error title=PDD ❌ 退出码 5`，
  `DeliveryResult.error_tail`（sender 已脱敏）在 run.log/events.jsonl/journal 里都不存在；
  旧 bash 版 11-02 特意补过 http/退出码/耗时/正文/错误五项，重构迁移只迁了成功判定。
- 修正：`flow.py` 的 notify 行追加 `http=<code>`（非 None 时）与 `error=<脱敏尾巴>`
  （非空时）；成功路径也带 http 码（与旧 bash 版一致），error_tail 为空则不打 error。新增两条测试钉住 http_error 与
  network_error 两种形状的诊断留痕。

### C10 2026-12-03 — 执行期出错时前台被抢 → 立即停止 + 专用通知
- 证据：12-03 02:38 手动真机跑，`StageFailure rc4` 时 `last_activity=com.capswriter.tkm.ime.HostActivity`；
  run.log 里 `back -> rejected` / `tap -> rejected` 反复出现——前台早被输入法抢走，
  继续点没意义，但旧代码照旧重试到 rc4 并只发通用的「❌ 退出码 4」。
- 修正：`bootstrap.py` 捕获 `StageFailure` 后读一次 `device.focus()`，`focused_package`
  （或 `resumed_package`）非 PDD → 记 `stats["foreground_lost"]` + run.log 一行；
  该标记经 `RunDeps.foreground_lost` 传入通知，`render_notification` 走新分支：
  标题 `PDD ⚠️ 被抢前台`，正文「今天没完成…被别的 App 抢走了…需要你手动重做一次」，
  末尾附抢走前台的包名供查证。焦点读取失败只记日志、
  不改业务。`PDD_PACKAGE` 提成模块常量，替掉原来两处硬编码。
- 边界：只覆盖 stages 段的 `StageFailure`（就绪/入口/福袋）；点亮段 rc6 不动
  （那是「点了但进度没变小」，前台仍在 PDD 上，不是被抢）。测试零回归。

### C11 2026-12-05 — V3-A Recovery Supervisor：前台保护扩到全程 + 先记账后开枪 + 受限重启
- 证据/动机：C10 只在 `StageFailure` 之后查一次焦点，点亮/核实/浏览/收尾段内被抢无人发现；
  `flow.run_once` 旧序是 `execute → record_intent → record_receipt`（开枪后才记账，
  违背 journal.py 自己的「先记账后开枪」契约——动作已发、进程在 record_intent 前崩溃
  会丢未决意图）；`bootstrap` 旧 C10 用 `focused_package or resumed_package` 判被抢，
  无法区分「第三方占前台」与「焦点读不到」，且可被 resumed 覆盖已确认的第三方窗口。
- 修正（新增 `src/pddcheck/recovery/`，业务层只依赖 domain/storage/标准库，纳入
  `test_boundaries.py` 扫描；详见 docs/refactor-v3/）：
  1. **终止信号（ForegroundLost/UnresolvedAction/StorageHalt/FocusUnavailable/
     RecoveryExhausted）派生自 BaseException**，结构性穿透所有 `except Exception`
     （§2.1「穿透所有普通异常处理层」）；命中即走**唯一**既有 C10 通知分支
     （run_once 顶层 `except ForegroundLost`→改 rc7+包名→复用 terminal_plan/
     render_notification；bootstrap 末尾兜底再一道），**不新建第二套终止/通知路径**，
     C10 文案逐字不变。
  2. **verdict_from_focus 三态裁决**（PDD / STOLEN / UNAVAILABLE）：focused 优先、
     resumed 仅在 focused 缺失时兜底——**绝不以 resumed==PDD 覆盖已确认的第三方 focused**；
     读不到=UNAVAILABLE（有界只读重试），≠被抢、≠崩溃。
  3. **ActionGateway 统一派发**：业务动作 `record_intent` 先于 `device.execute`；
     intent 落盘失败→StorageHalt（零设备动作，不先操作再补记）；wrong_window_* 回执
     →重新读焦点区分被抢/纯拒绝/读不到；UNKNOWN→保留未决绝不重发。
     无 gateway（47 案基线）的 legacy 分支**同样先记账后开枪**（修 §5 顺序）。
  4. **Journal.unresolved_intents** 把 `unknown_execution` 回执排除在「已解决」之外
     （§2.2 跨崩溃/跨日/回滚**保留**，绝不因重启清除未知动作）；并新增
     `supervisor.assert_no_prior_unresolved()` **同活动周期派发门禁**——同 run_id
     （=同 business_date 的签到周期，含当天 --force 重试）内存在未决 LIGHT/TAKE 时，
     派发新枪前抛 UnresolvedAction（→ 按无法核实 rc6 收手，不点、不写标记）；跨日的
     旧未决仍保留、不清除，但属另一活动周期不阻断今天（避免永久 brick 每日签到，
     §5「跨日期不能误恢复昨天的业务」）。
  5. **CheckpointStore**：已验证业务状态原子落盘、schema 版本化、history 保留、
     未决动作快照、device/account 命名空间隔离、sequence 单调；写失败 fail-closed
     （RUN_COMMITTED 例外：日标记已落盘后降级为 note，I11 同款）。
  6. **RecoverySupervisor + RecoveryPolicy**：§7 安全矩阵代码化（每行 parametrize 测试）；
     只读重试≤3、页面恢复≤2、App 重启≤2（跨同一次 run 累计，实例级计数）；
     `domain.Deadline.child` 保证嵌套不重置预算；崩溃重启三重前置（无第三方前台 ∧
     无未决业务动作 ∧ pid 不在 ∧ 预算内）；总时间预算 600s（systemd TimeoutStartSec=25min=
     1500s 之下，见 ADR-001 D9）。
  7. **StageRunner guard 回调** + flow 的 `_fg_guard`/`_dispatch_action`：§9 十种抢占场景
     各有测试（含 wrong_window 在 except Exception **内部**抛出仍穿透的负对照——
     这是 Halt 必须 BaseException 而非 Exception 的唯一结构理由，见 mutation M1）。
- 边界（不退化）：47 案行为基线（不注入 gateway/supervisor、无 focus 能力设备
  guard_enabled=False）逐字不变；无 `run_once` 裸重跑（§2.3，`allow_full_run_restart=False`）；
  本机只保证「可追踪 + 防重复发送」，不宣称远端 exactly-once；崩溃受限重启、
  恢复总耗时、检查点自动续跑为**离线验证**，真机项见 docs/refactor-v3/recovery-acceptance.md §6。
- 测试：新增 `tests/recovery/`（collect 108 项：分类 28/矩阵+预算 26/检查点 10/
  网关顺序+UNKNOWN+前台护栏 10/前台×10 10/端到端顺序+同周期门禁 8/负对照 3/监督器 13，
  其中 §7 矩阵以 parametrize 展开 16 行）；另在 `test_stages_wiring.py` 加网关记账 2 项。
  变异测试 M1–M5（Halt→Exception、intent 顺序还原、
  unknown 算已解决、未决检查移除、resumed 覆盖 focused）各自使对应保护测试变红后
  逐字恢复，证明保护 load-bearing 而非空断言。C10 原测试（test_stages_wiring 的
  foreground_lost、test_notify 的 foreground_lost_overrides）**全部继续通过**。
  全量回归与 C10 原测试均通过。

### C12 2026-12-05 — GitHub Actions CI（三门禁）+ 静态基线清零 + 一处潜伏 NameError
- 动机：仓库此前无任何 CI（无 `.github/`，actions 启用但 0 次 run）。按
  `running-tests-and-reflecting` 的分层模型补 push/PR 门禁。
- 新增 `.github/workflows/tests.yml` 三个 job：
  - **quick**（ubuntu/py3.11，核心套件 recovery/workflow/integration/contracts/storage/
    device/notify/cli，<5 分钟）——单独成 job 让慢档挂了不掩盖核心回归的分账；
  - **full**（ubuntu+windows × py3.11+py3.13 矩阵，`fail-fast: false`，全量 589 项）——
    生产 102=py3.13，3.11 是 requires-python 下限；失败时上传 pytest 原始输出为
    artifact（固定现场）；`defaults.run.shell: bash`（windows 默认 pwsh 会炸 forensics
    步骤的 `mkdir -p`/`[ -d ]`）；
  - **static**（ruff + mypy）。
  - `paths-ignore` 只跳 `*.md`/LICENSE（gitignore 语义无斜杠即匹配任意层级）——
    **不整目录忽略 docs/**：`audit_claims` 的 c_baseline/c_callcount 读被跟踪的
    `docs/refactor-v2/t16-*.json` 数据文件，整目录忽略会把数据改动静默跳掉（丢点）。
- 静态门禁口径（据实定，不假装干净）：
  - **ruff gate = `--select F,E9`**（运行即炸类），基线 12-05 **清零**。全默认规则集
    （E4/E7 风格 247 条）是历史欠账，首门禁前逐条清会淹掉真信号，故只守 F,E9 不回潮。
  - 清基线时抓出**一个真 bug**：`domain/vision.py` 用了 `require_opt_str` 却没导入
    （F821）——`TextToken.__post_init__` 一旦被调用即 NameError；585 项测试全绿却从没
    构造过 TextToken（src/tests 双向 grep 均为零），**这正是「宣传的功能没有断言它的
    测试」的缺席形状，靠静态门禁而非测试抓到**。已补导入。
  - 顺带清 5 处死代码（bootstrap 旧 page_text、config/__init__ 重复导 LegacyConfError、
    legacy_conf 未用的 walrus、batch 未用 t0、flow 未用 sleep）——纯删死变量/死导入，
    行为逐字不变（清理后全量 585 passed/0 failed 坐实）。
  - **mypy strict = advisory（`continue-on-error`）**：全仓 247 错、连 recovery 新代码
    也有 60（多为无类型注入参数 duck，strict 需大量 `# type: ignore` 或重构），直接
    gate 必挂；只报不拦，留作趋势。收紧路径＝逐模块清零后再转 gate。
- 测试有效性（Iron Law：见过红）：顺手把 `test_scenarios_never_real_sleep` 从
  「5 秒墙钟阈值」改成「计数 `time.sleep` 调用=0」——旧断言在机器负载高时假红
  （本机并行双套 pytest 实测 6.8s>5s 压爆，单独跑 1.87s 绿），墙钟时长不是
  「无真 sleep」这条性质的合法 oracle。新断言已做红绿对拍：注入一次 `time.sleep`
  →断言红（`基线场景表触发了真 sleep`）→ 还原→绿。
- 依赖边界核实（决定 CI 不装什么）：device/vision 测试全走注入 runner
  （Scripted/FakeEngine），**不依赖真 adb/tesseract/Pillow**（Pillow 用例自身
  `pytest.skip`）→ runner 只装 pytest，无需 apt 装 OCR 栈。
- 待办（首推后）：新 workflow 需先落默认分支登记；fork/仓库 Actions 若报 disabled，
  网页点一次「I understand…」再触发。首推后回读 run 结果，任何一格红按阶段④定性
  （环境 vs 代码）再动。



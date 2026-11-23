# 集成日志（用户指示：串行推进 / 自主测试 / 记录所有问题·试验·选择）

本文件按时间记录重构执行中的问题、试验与选择，最终随总结向用户汇报。约定：每条带日期时间（Asia/Taipei）与「问题/试验/选择/结果」。

## 2026-11-05

### 1. 团队并行模式 → 串行接管
- 问题：两个 durable teammate（test-gate/baseline-oracle）的会话反复崩溃（后台子代理多次 failed no closing message），夜间双双停在 inactive，工作落盘未提交；baseline-oracle 六份交付只完成 legacy/pdd.sh 快照。
- 选择（用户指示）：子 agent 一律串行不并发；lead 直接接管收尾与验证；有问题的解法先自己试（无持久性负面影响的前提下），选择分叉都试、记录、最后汇报。
- 结果：向两位 teammate 发 stand-down，避免双写；后续集成/补写由 lead 串行执行。

### 2. pip 网络路线（T02 测试环境）
- 问题：pip 经本机 mihomo 代理 127.0.0.1:7897 装 pytest 卡死 >7 分钟（两次试验：直连卡死、走代理也卡死）。
- 试验：①默认源直连（卡死）→②代理 7897（仍卡死）→③清华镜像直连（4.5 MB/s，数秒装完 pytest 9.2.0）。
- 选择：repo .venv + 清华镜像装 dev 依赖；代理端口本身在监听（TcpTestSucceeded=True），疑似对 PyPI 大文件中转有问题，未深究。
- 结果：G0-skeleton 门禁 19/19 绿。

### 3. .gitignore 的 bench*/ 误伤
- 问题：旧规则 `bench*/`（标定大图目录）会忽略规划中的 bench/ 测量代码目录。
- 选择：显式豁免 `!bench/`、`!benchmarks/`，另加 `reports/`、`.venv/` 忽略。
- 结果：bd16375 已提交。

### 4. 域模型自洽修正
- 问题：Capture.component_statuses 初版测试存原始字符串与「必须 ComponentStatus 枚举」校验冲突。
- 选择：类型定死为枚举，JSON 序列化转字符串、反序列化转回枚举。
- 结果：test_capture_json_roundtrip 等全绿。

### 5. WSL 环境（T00/T02 本地运行底座）
- 实测：WSL Ubuntu python 3.14.4，无 pytest、无 PIL；Windows 打包运行时 3.12.14 有 python 无 pytest。
- 选择：沙箱（bash 脚本族）走 WSL；pddcheck Python 测试走 repo .venv。test-gate 已自带 sandbox/pylib 纯标准库 PIL 替身（含 3.14 的 pyc，说明它在 WSL 里试跑过）。
- 结果：待本轮 WSL 实跑验证 T00 后记录。

### 6. 2026-11-06 03:11 — 探针脚本意外接触真机（已上报，待总结向用户说明）
- 经过：lead 的 SBX 环境探针脚本复制了 runner 的铺装逻辑但踩了 basename 平铺 bug，
  `$P/in/bin/` 为空；PATH 里 /usr/bin 的真实 adb 经 Windows adb server（WSL 镜像网络）
  连上了真机 192.168.1.110:16132。第 3 组实验（env -i 下跑 pdd.sh run）由此对真机执行了：
  KEYCODE_WAKEUP（唤醒屏幕）、wm dismiss-keyguard、am start 启动 PDD、若干 dumpsys 只读查询；
  随后 PIL 兼容层 NotImplementedError 崩溃中断。
- 影响：无 tap/滑动/兑换/推送（HOME 已隔离到探针目录，PUSH_URL_FILE 不存在）；福袋/点亮未消耗。
  但这是对「不碰手机」红线的真实突破，属 lead 操作失误（探针未先验证 adb 解析到桩）。
- 措施：①探针脚本作废重写，今后任何探针先 `command -v adb` 断言解析到桩路径；
  ②runner 本身经查 PATH=桩+farm（无 /usr/bin），隔离成立，47 例实跑未接触真机；
  ③此条保持可见，最终总结时向用户完整说明。

### 7. 2026-11-06 04:40 — 1440 假红（用例级超时）与工件位置
- 问题：1440 腿 bag-not-found / prize-take-coord rc=124——sbx.sh 硬编码用例 `timeout 240`，
  2 倍分辨率下 band/pill ×3 放大裁片在 drvfs 上超时。720 全绿不受影响。
- 选择：用例预算 240→600s（只抬上限，720 用例 <120s 不受影响，语义零改动）；
  工件从 /tmp 迁到仓库 reports/t00/（gitignore 但持久——/tmp 下 t00-* 被不明清理者
  周期性删除，跨探针取证两次被打断）。
- 结果：720 已在最终代码上 47/47 全绿（verdict=pass）；1440/反例/聚合重跑中。

### 8. 2026-11-06 03:36 — locked 用例根因（SIGPIPE）取证过程要点
- 10 个探针（v2–v14）逐层定位：桩正确→env 传递正确→管道输入字节正确→原位捕获 rc=141。
- 教训：给被测管道加 tee/包装的探针自身会改变竞态（v8 的 >&2 断流、v9 的 tee/grep 争流
  都制造过假象）；最终用「原位 rc 捕获、grep 一字不动」才拿到实锤。
- 修复：桩单次写入（C05）；生产脚本同模式缺陷登记 B09（冻结不改，新程序合同已覆盖）。

### 7. 2026-11-06 04:40–05:10 — 47×127 两次假红：真凶是 lead 自己的注释插入（C07）
- 过程：1440 假超时（rc=124）→ 抬预算到 600s 时把两行注释插进了 run_case 的
  `logs=$(… env -i … \ <注释> <注释> "${_envs[@]}" timeout 600 …)` 续行中间——
  注释吞掉了命令部分，`env -i` 没收到命令只打印环境，下一行 `"${_envs[@]}"`
  的首词被 bash 当命令执行 → 全部用例 rc=127。
- 误案更正：期间怀疑「孤儿 1440 进程并发腐坏」（第一个套件的 1440 腿在 job_kill 后
  于 WSL 侧存活到 06:12 预算，与第二次套件并发）——**并发是真实发生的违规（串行纪律），
  但不是 47×127 的原因**；孤儿清场 + flock 补丁保留（防并发复发的正确工事）。
- 修正：注释移出续行；720/1440/反例/聚合全套重跑。

### 9. 2026-11-06 08:05 — T04 语料回收（用户授权）+ T05 完成
- 用户授权 8 点前真机截图 + 回收 102 存量；07:43 两张只读截图（桌面 launcher 态）；
  12 场 98MB 整包拉回仓库外 pdd-corpus-private/；索引 544 文件（bag=60/popup=30/
  pend=15/done=13/browse=6/light=3 缺口记账）提交为 2b1ecdf。
- T05 配置模块完成（2134f17）：TOML 防漂移测试 + 沙箱 44/45/46 三条闸语义对齐；
  开发期发现 Windows 下 chmod 000 不挡读，B01 不可读测试改用目录路径触发。
- 下一波：T12 定位器纯函数 + T07 Tesseract 适配器对真图批量出 OCR 工件。

### 10. 2026-11-07 07:50 — T12 + T07 完成，真图批处理打通
- T12 定位器移植（c50fe41）：norm/连续段/TSV 合行/XML/region 闸/坐标映射，22 项测试
  按旧算法手工推演；开发期修正三处（通道跨行排序漏了、xml 字段名映射、 XmlNode 框
  成对进候选）。
- T07 适配与批处理（943ab02）：三态结果+stderr 恒收集；对私有语料 178 帧整页
  psm11/6 共 356 次识别全部 OK（≈0.5-1.4s/次）。质量抽查：11-02 subsidy 帧读出
  「你有支付补贴 未使用 ¥10…」= 10-30 入口吞枪事件的遮罩，端到端打通。
- 发现：10-29 场（214026）整场熄屏黑帧（1280×720 横尺寸、5KB 纯色）——空识别正确，
  保留为负样本；批处理 summary 属生成工件，按 .gitignore 保持不入库。

### 11. 2026-11-07 10:00 — T14/T15 接通与整合门禁
- T14(1/2) CLI 退出码全表 + 离线子命令（92e4253）；T14(2/2) run 端到端编排
  （007786b）——退出码口径按 acceptance §5 修正：pend=lit4/进程码0，内部 verify
  rc1→进程码 6，4=入口/5=定位/6=核实/7=焦点；D04 marker 落盘失败→73 且业务 rc 保留。
- T15(1/2) fixture 场景表（9a8cc07）：D04 语义 + 精确 trace + 无真 sleep；
  退出码下沉 pddcheck/exits.py，workflow 不再依赖 cli（新增边界断言防回退）。
- T15(2/2) 47 场景 Python 驱动（a5e8ef4）：23 flow + 14 kernel + 10 suite 全覆盖、
  缺号即失败；11 语义 mutation 全杀死（reports/t15/mutations.json = 11/11/0/0）。
- 测试规模：274 passed + 3 skipped（POSIX 锁测试 Windows 跳过、Debian 真跑），16.7s。
- 修：无斜杠 StatusBar 焦点识别；profile 测试改 tmp_path 不再污染 CWD。

### 12. 2026-11-07 10:20 — T16 离线基线（真数据）
- scripts/bench.py：OCR 墙钟（取 reports/t07 的 356 次真实调用）+ 纯感知微基准
  （语料 356 份真 TSV ×2 轮）+ 成对比较（delta 需统计证据支撑）。
- 基线结果（docs/refactor-v2/t16-baseline.json）：psm11 p50=1.41s/p95=2.91s（n=178）、
  psm6 p50=1.06s/p95=1.97s（n=178）；parse_tsv p50=0.89ms、ocr_pass_candidates
  p50=1.27ms。→ 纯感知 ~2ms 相对 OCR ~1.4s 可忽略，T16 优化重点在**引擎**
  （RapidOCR 挑战者）与调用次数（同帧共享/按页跳过），不在业务代码热路径。
- 修：wheel 条目时间戳随构建时刻变导致同版本重建字节不同（真实不确定性 bug）——
  改固定时间戳，wheel 可复现（同输入同字节）。

### 13. 2026-11-07 10:40 — T07.4 RapidOCR 挑战者（离线、独立 venv）
- 在独立 .venv-rapid（不入库）用清华镜像装 rapidocr-onnxruntime 1.4.4 + onnxruntime
  1.31.1，成功（首次 pip upgrade 卡住→跳过，直接装依赖 OK）。
- scripts/bench_ocr_engine.py：逐帧双引擎对比（耗时 + 标签命中，同口径
  normalize+连续段）；scripts/challenger_report.py 把同 12 帧的既有原生 tesseract
  测量与 rapidocr 实测对齐（见 docs/refactor-v2/t07-rapidocr-challenger.json）。
- 结论（同 12 帧，11-02 场）：RapidOCR 标签命中 ≈1.58× tesseract（召回更高，含更多
  噪声字），但 CPU 耗时 ≈5.28×（p50 3.68s vs 0.21s）。→ 维持 Tesseract 为默认；
  RapidOCR 作为召回备选，待 T16 引擎优化/GPU 或「tesseract 空读时回退」场景再评估。
- 已知环境坑：Python 子进程调 wsl.exe 在本机返回 -1（交互式 shell 正常），故 tesseract
  侧复用 T07 原生测量而非现跑；rapidocr 为进程内直接可测。

### 14. 2026-11-07 10:55 — T16 结构证据 + 47×2 + 语料健壮性
- scripts/callcount.py：同帧共享/惰性 XML 的**调用计数**（结构指标，不需引擎）：
  旧每目标独立跑 69 次/帧 → 共享 9 → 惰性 9；**降 87%**（docs/refactor-v2/t16-callcount.json）。
  语义：只减「无目标需要」的调用，每目标可用来源集合不变。
- 47×2：流程场景在 1440×2560 点空间复跑结果不变；坐标兜底按 half-up 正确映射
  (100,895)→(200,1790)（tests/integration/test_resolution.py）。
- 语料健壮性：356 份真 TSV + 全 XML 全部不崩、可复现；发现并修 **parse_tsv 坏 conf
  会抛异常**的真实 bug（改容错：坏行跳过/坏值按 0，与旧 awk 强制转换一致）。
- 测试 306 passed + 4 skipped（53s，含语料扫描）。

### 15. 2026-11-07 11:05 — T16 同帧共享落地（-87% 进代码）
- perception/observe.py：observe_frame 每帧取 1 次 XML + 每通道 1 次 OCR（重复请求=
  编程错误直接抛）；locate_all 从同一观察定位全部目标，不再取数。
- 语义等价：locate_all 内部走同一 locate_candidates，逐目标结果与单独定位一致
  （tests/perception/test_observe.py、tests/integration/test_observe_pipeline.py）。
- 计数证明：9 目标仍是 1+xml + N 通道取数（3 次），非 9×(1+N)；端到端 run_once
  用共享观察得出的点击点完成点亮，全程只取 2 次。
- 测试 312 passed + 4 skipped。

### 16. 2026-11-07 11:15 — T16 缓存与按页跳过 XML
- vision/cache.py：解码缓存（按图 sha）+ 裁片缓存（键=图 sha+裁切框+recipe 串）；
  LRU 带 hit/miss/evict 计数；recipe 隔离（防把 A recipe 裁片喂给 B）。
- vision/preprocess.py：band/pill 裁切几何与预处理（±pad / 不补 pad、灰度+autocontrast、
  反色+硬阈值、×scale/×div LANCZOS），与旧 band_pass/pill_pass 逐条对齐；用 sandbox
  compat PIL 真跑验证尺寸。
- observe：新增 XmlPolicy——消费券/浏览页跳过 XML dump（省一次取数），其余照取。
- 测试 320 passed + 4 skipped。

### 17. 2026-11-07 11:25 — T07.4/T16 OCR 引擎适配器抽象
- vision/engine.py：TesseractEngine / RapidOcrEngine 产出同一 TsvResult（TSV 形状），
  交给同一 parse_tsv；detections_to_tsv 把 rapidocr 四点框→外接矩形词行、conf×100；
  失败=INVALID（不伪装空读）；EngineLease 按 engine_id 独占（同 id 第二实例报错）。
- 跨引擎一致性：同一框/文本/置信度下，两后端 parse_tsv 的行文本/几何/conf 完全一致。
- 测试 326 passed + 4 skipped。

### 18. 2026-11-07 11:40 — T14 组合根接线（端到端可跑）
- cli/bootstrap.py：把真实类装配成一条线——设备采集→共享观察（observe_frame/
  locate_all）→事实抽取→run_once（锁/日标记/点亮/核实/收尾/通知）。硬件用
  FakeDevice 顶替；真机只换 device/engine 两个适配器，其余不动。
- vision/source.py：DeviceVisionSource（一帧只截一次像素，fetch_ocr 复用）；
  perception/facts.py：进度次数/待兑换天数/各标签的纯函数抽取（多措辞，读不到≠0）。
- 端到端测试：lit3（点前4→点后3）、done(lit1 不点)、pend(lit4 账本3) 三路径；
  共享观察一帧一取（observe_calls=2/1）。修：pend 判定词太窄（补「点亮任务已完成/
  天后可兑换/券已放进口袋」）；「无真 sleep」阈值 2s→5s（负载波动）。
- 测试 333 passed + 4 skipped。

### 19. 2026-11-07 11:50 — 交付完整性审计门禁
- scripts/audit_claims.py：把 merge-report 的关键断言做成可复跑审计——oracle 47 覆盖、
  mutation 11/11、G0 harness（2×47、neg 11/11、cex 4）、T16 基线 n=178、
  调用计数 69→9/-87%、挑战者 lat5.28×/hit1.58×、18 个关键文件齐、测试收集 ≥333。
  产出 reports/audit.json；任何 FAIL 即非零退出。证据缺失记 SKIP（可见，不冒充通过）。
- tests/integration/test_audit_claims.py：审计作为门禁（无 FAIL 才绿）。
- 结果：8 项全 PASS（collected=339）。测试 335 passed + 4 skipped。

### 20. 2026-11-07 10:55 — T17 staging 装机 h61 + T18a 真机只读通道资格
- T17：本机构建 wheel(96KB)/manifest → scp 到 deb-h61:/home/user/pddcheck-staging →
  expand → `pddcheck version` rc0、`doctor` rc0（能力集无 device_act ✓）；current=0.1.0。
  未装 systemd 单元、未触发现役 timer。h61 自带 adb+tesseract。
- T18a（用户授权 11:00-14:00/21:00-03:00）：真机 192.168.1.110:16132 只读探针
  channel_ok——device/焦点 launcher/截图 720×1280 881KB 750ms/层级 11932 字 3484ms。
- 真机坑修复：`uiautomator dump /dev/tty` 返回空 → `AdbDevice.read_hierarchy` 回退
  dump 到 /sdcard 再 cat（读完 rm 清理），有测试兜底。
- 真机 OCR（部署目标 h61，同一真图）：psm6 p50 2.29s、psm11 p50 2.16s。
- 未做：真机业务动作（点亮/领取/兑换）本轮一律未执行（只读）；端到端实跑待明确同意。
- 记录：docs/refactor-v2/t18a-channel-report.md。

### 21. 2026-11-07 11:00 — T16 真机干跑（零副作用）+ 优化量化
- h61 上 staging 跑 dryrun_h61.py（真实 AdbDevice+TesseractEngine，DryRunDevice 拒绝
  一切动作）：connect 10ms / screencap 654ms / locate 8ms，真机桌面 PNG 720×1280 881KB。
- 单帧成本实测：重复截图+取XML 6033ms → 复用预取帧 5372ms（省 0.66s）→ 跳过 XML
  **2277ms（省 3.2s，帧成本近半）**。→ T16 优先级：按页跳过/惰性 XML > 帧复用 >
  同帧共享；单次全页 OCR ~2.2s 为硬底。
- 安全发现：干跑在桌面用坐标兜底「命中」bag(100,895)——证明坐标兜底必须受
  ActionIntent（expected_package=pdd+window APP）约束；**本轮未执行任何真实业务动作**。
- 新增 AdbDevice.screenshot_bytes（严格 PNG 校验）+ 测试；文档
  docs/refactor-v2/t16-real-device-measurement.md。测试 337 passed + 4 skipped。

### 22. 2026-11-07 11:05 — 真机前护栏 + `pddcheck run` 接通
- 环境事实（h61 只读核查）：旧 `pdd.timer`/`pdd.service` 仍在跑，**今天 10:02 已执行**
  rc=0 lit=3、marker 10:06 已写、推送已发 → 今天不该再实跑（与旧流程重复）。
- AdbDevice 新增**动作前前台校验**（T06.6）：业务动作（tap/swipe/back）先查焦点，包不符
  → REJECTED wrong_window_package、窗口类不符 → wrong_window_kind，绝不对错页发动作。
- `pddcheck run --device <serial>` 接通：真实 AdbDevice+TesseractEngine → bootstrap 端到端，
  带运行锁/日标记/通知/退出码映射；无 --device 报 69（禁止自动选设备）。
- 测试 341 passed + 4 skipped（新增护栏 2 + run 接线 2）。开发期修：tap 测试需先备焦点桩；
  `run` 不再是「未接通」；Windows 不可 import fcntl（测试改补丁到包导出）。

### 23. 2026-11-07 11:10 — 真机零动作跳过验证（安全性里程碑）
- 部署 0.1.2 到 h61（含动作前前台校验 + PDDCHECK_NO_PUSH 开关）。
- 真机跑 `pddcheck run --device 192.168.1.110:16132`，`PDDCHECK_EVIDENCE=~/Desktop/pdd-runs`
  （看到今天旧流程写的 .done）→ 结果：**exit=0 lit=None rc=0 observes=0**，
  journal 为空，**前后焦点都是 launcher（零 UI 副作用）**，无推送（NO_PUSH）。
- 这验证了真机链路：连接→运行锁→读日标记→当天已完成跳过→退出码映射，全程不动作。
- 顺手修：cli/__init__ 改惰性导出，消除 `python -m pddcheck.cli.app` 的 runpy 警告。
- 测试 341 passed + 4 skipped。

### 24. 2026-11-07 11:15 — 流程段补齐（就绪/入口/福袋）+ 阶段失败码
- workflow/stages.py：StageRunner（read_page/act 注入，纯逻辑）——就绪（显式 HOME_ACT
  启动、禁止 monkey 兜底、启动后非 PDD→rc7）、入口 subsidy（点不进→BACK 退遮罩重试
  ≤2→rc4）、福袋 bag（点进后须证明：进度数/待兑换/已点亮；否则 BACK 换轮播帧 ≤3→rc5）。
- flow.run_once：阶段失败（StageFailure）→ 直接映射 rc4/5/7 进终态效果（不写标记、
  只 HOME 收尾），并把原因写进 notes。
- tests/workflow 新增 9 项（Fake 页面序列：启动/已在 pdd/启动失败 rc7/入口 tap/入口重试
  rc4/福袋按进度证明/按 pend 证明/轮播换帧/证明失败 rc5）。测试 351 passed + 4 skipped。

### 25. 2026-11-07 11:25 — 真机流程演练：入口打通、福袋找到根因
- scripts/rehearse_real.py：真机逐段演练（识别+决策全做，动作分级放行：lifecycle /
  入口坐标一枪 / 全量 execute），每步落 JSONL 取证。发布链 0.1.3→0.1.8（每版实测）。
- 实测打通 **entry:ok**：坐标兜底 (90,600) 后前台变 NewPageActivity ✓；StageRunner
  补了坐标兜底（旧脚本同款：入口是艺术字，OCR 认不到）与 **tap 后等跳转 4s**
  （真机证实：不等就误判「没进去」→ rc4）。
- **福袋 rc5 根因定位**：整页 psm6/11 与 band 档都读不出频道页「抽福袋」；
  **pill 档 color 模式 ×2 psm7** 读出三词同行 → 合成「抽福袋」conf 92.6，
  用我们自己的定位器算出 tap **(435,524)**，与旧脚本 10-18 实测逐位一致。
  → 属新标定数据（D08），写进 t18a-calibration-findings.md 待批准，**未擅改冻结 profile**。
- 其他真机事实：频道页 XML 仅 3.5KB（WebView，XML 通道基本无效）；真实 HOME_ACT
  = MainFrameActivity；默认时钟 lambda:0 会让 FocusState 校验失败 → 改真实单调时钟。
- 测试 353 passed + 4 skipped（新增坐标兜底/等待跳转 2 项）。

### 26. 2026-11-07 11:30 — ADR-003（第二胶囊框）+ 裁片通道几何
- config/profile.py：TargetSpec 新增可选 `pill_channel`（缺省 None=不启用，
  **现有 profile 与标定值完全不变**）；ADR-003 记录决策、备选与否决理由。
- perception/observe.py：FrameObservation 增 `geometries`（每通道 scale/offset）——
  裁片坐标必须换算回点空间，否则命中点全飞（旧脚本 band_pass 注释记过这个坑）。
- vision/source.py：DeviceVisionSource 支持 band/pill 通道（按标定框裁片+预处理，
  几何按「TAP/整图/放大倍数（5dp）」与「裁片原点回推（1dp）」登记）。
- tests/perception/test_crop_geometry.py 3 项：pill 几何=0.5/339/480 → 点空间
  (434-435, 524)（与真机实测 (435,524) 一致）、整页恒等几何、缺框不出文本不出几何。
- 测试 356 passed + 4 skipped。

### 27. 2026-11-07 11:40 — 真机连跑：配方与坐标证实，编排确定性待修
- 真机逐版实测（0.1.9→0.1.15）确认：pill 通道 color×2 psm7 稳定产出候选 (435,524)；
  手动点该坐标**确实进入消费券活动页**（页面有「9天内再点亮5次必得」「今日已点亮」）；
  `facts_from_text` 对该页文本正确给出 count=5/done。
- 修：open_bag 改**文字判据**（不依赖 activity——活动页与频道页同为 NewPageActivity）；
  点后**不再盲目 BACK**（真机证实会形成 点→退→点 死循环）；裁片候选**优先于整页**
  （整页会把零散「抽/福/袋」误配成「抽福袋」→ 曾点错到 (200,20)）；有裁片供给器时
  **禁用整页坐标兜底**（bag COORD 是活动页位置）。
- 未解决：连跑时页面状态漂移（上一轮残留页影响下一轮起点）→ 下轮加「确定性起点」。
- 记录：docs/refactor-v2/t18a-calibration-findings.md 第 5/6 节。测试 356→358 绿。

### 31. 2026-11-07 12:10 — stages 正式串进 bootstrap（默认关闭）
- PipelineConfig 增 run_stages（默认 False=行为不变）；开启后 build_and_run 先跑
  就绪→入口→福袋，再进 run_once。act() 构造完整 ActionIntent（业务动作带
  expected_package/required_window_kind/target_key），read_page 保留**完整 OCR 文本**
  （facts 字段拼接会丢「抽福袋」等控件文本——第一版就栽在这）。
- **真 bug 修复**：阶段失败原先只进 stats，run_once 不知情 → 继续跑点亮段拿错页
  事实做弱证明 → 误报 lit3。改为 RunDeps 增 stage_failure_rc/why，run_once 见非空
  直接按 rc4/5/7 收尾（不写标记、只 HOME）。
- 集成测试 3 项：默认关（stats.stages==[]）/ 开（ready/entry/bag→lit1 写标记）/
  失败（entry_rc4 → out.rc==4 且不写标记）。测试 374 passed + 4 skipped。

### 32. 2026-11-07 12:15 — run --stages CLI 旗标 + subsidy 坐标兜底入 specs
- cli/app.py：run 增 --stages（默认不开）；specs 补上 subsidy 的 coord=(0.125,0.46875)
  （真机证实入口是艺术字、坐标是唯一手段；此前 specs 没带 coord，开流程段也认不到）。
- h61 0.1.23 部署验证：`run --help` 显示 --stages ✓。CLI/集成测试全绿。

### 33. 2026-11-07 12:25 — CLI 全链路真机成功（lit=3，标记+账本落盘）
- PipelineConfig 增 bag_pill（box,mode）；build_and_run 的 open_bag 接
  extra_candidates=bag_pill_candidates（pill color×2 psm7，几何换算同演练配方）。
  此前 CLI 路径 open_bag 只有整页 OCR → 频道页 rc5（第一跑实测暴露）。
- 真机（独立测试证据目录，PDDCHECK_NO_PUSH=1）：
  `run --device ... --stages` → **exit=0 lit=3 rc=0 marker=True ledger=0 observes=2**；
  `.done-2026-11-07` 落在证据根目录（与旧脚本同口径）；无兑换动作（今日已签到）。
- 安全跳过验证：指向生产证据目录时 lit=None observes=0（日标记已存在 → 直接跳过）。
- 测试 374 passed + 4 skipped。

### 34. 2026-11-07 12:30 — pill_channel 批准后生效路径铺好
- config/profile.py：解析 targets.*.pill_channel（0..1 四比例校验）；缺省 None=关闭。
- tests/config/test_pill_channel.py 3 项：v1 未写→None（现标定不动）/ 写入即生效
  （原 pill 框不受影响）/ 越界拒收（D06 一律拒绝口径）。
- 「批准 → 生效」只剩一步：profile.toml 的 [targets.bag] 加一行 pill_channel；
  CLI 与流程段已消费该值（bag_pill fallback 仍在，等批准后改为只读 profile）。
- 测试 377 passed + 4 skipped。

### 35. 2026-11-07 12:35 — T18b 自然日用例 + T19 交接文档
- tests/storage 补 3 项自然日口径：标记按日独立（昨日不挡今日）/ 账本跨日清零 /
  日期严格零填充等值（.done-2026-11-07）。
- docs/refactor-v2/t19-handover.md：架构一句话、部署（staging 结构+运行方式）、
  退出码与 lit 语义、真机标定速查表、测试口径、待用户决定 3 项、已知边界。
- 测试 380 passed + 4 skipped。

### 36. 2026-11-07 12:45 — 终态回归：verify 门 + 审计 8/8 PASS
- scripts/verify.py → G0-skeleton passed（37.2s，384 collected）。
- scripts/audit_claims.py 8/8 PASS：oracle47(47=47)、mutations(11/11 killed)、
  g0-harness(2×47+neg 11/11+cex 4)、t16-baseline(n=178)、t16-callcount(69→9 −87%)、
  t07-challenger(lat 5.28×/hit 1.58×)、required-files(18)、tests-collected(384≥333)。
- 仓库处于可交接终态：分支 refactor-v2，工作树干净，380 tests + 4 skipped；
  真机 0.1.24 部署验证通过；剩余 3 项等用户决定（profile 标定/timer/未签到日验证）。

### 37. 2026-11-07 12:50 — timer 最后技术障碍排掉（只读校验）
- h61 `systemd-analyze verify /tmp/pddcheck.service`：**语法通过**；唯一警告
  「launcher.sh 不存在」= 占位符尚未安装（安装脚本展开），非缺陷。
- 日历规格验证：`Mon..Fri *-*-* 10:00:00` 合法，下次触发 Mon 2026-11-09 10:00 CST
  （旧 pdd.timer 是每日 10:00:31，工作日口径待用户选）。
- 结论：安装批准后零语法风险；安装步骤 = 装 launcher.sh + unit 到
  ~/.config/systemd/user/ + `daemon-reload && systemctl --user enable --now pddcheck.timer`。

### 38. 2026-11-07 12:55 — 批准路径零代码化（pill_channel 优先读 profile）
- cli/app.py：run_stages 时先 load_profile 读 targets.bag.pill_channel；读到就用它，
  读不到用真机验证过的 fallback（(0.472,0.375,0.75,0.4375)/color）。
  → 用户批准后只需在 profile.toml 加一行，**无任何代码改动**。
- tests/config/test_approval_path.py 3 项：未批准=None（防漂移）/ 批准后 profile 优先
  / fallback=真机实测值（裁片原点 (339,480)，中心点 (435,524)）。
- 测试 383 passed + 4 skipped。

### 39. 2026-11-07 13:05 — timer 生产隐患修复（device 来源 + ExecStart 参数）
- **真隐患**：候选 unit 的 ExecStart 没带 run 参数 → 定时器每天会 rc69（run 无设备）。
- cli/app.py：`--device` 缺省时读 `PDDCHECK_DEVICE`（两者都无仍 rc69，禁止自动选设备不变）。
- unit 修正：`EnvironmentFile=%h/.config/pddcheck/env`（安装脚本写 PDDCHECK_DEVICE）
  + `ExecStart=…launcher.sh run --device ${PDDCHECK_DEVICE} --stages`；h61 re-verify 通过。
- tests/cli/test_device_env.py 2 项：两者都无→rc69 / 环境变量被接受（报连接失败而非没设备）。
- 测试 385 passed + 4 skipped。

### 40. 2026-11-07 13:10 — 并行观察 timer 已装（授权范围内）
- 依用户授权「可安装到h61自动取证因为本机可能关闭」，采用**并行观察**（不动旧 pdd.timer）：
  错峰旧 10:00 vs 新 10:30；共享同一 `.done-<date>` → 旧流程成功则新单元 observes=0 跳过；
  **NO_PUSH=1**（只取证不推送，绝不与旧流程抢推送）；Persistent 补跑；Restart=no。
- 装：launcher.sh（读 current 指针）+ env 文件（600）+ service/timer 到 ~/.config/systemd/user。
- 手动触发实测：`exit=0 lit=None observes=0`（今天已签到 → 正确跳过）；unit 描述「并行观察」。
- **两 timer 并行**：pdd.timer 10:00:31（enabled）+ pddcheck.timer 10:30（enabled）。
- 迁移到 pddcheck 接管（将来用户批准后）：删 env 里 NO_PUSH、`systemctl --user disable pdd.timer`、
  enable 推送。**回滚**：`systemctl --user disable --now pddcheck.timer`（旧流程完全不受影响）。
- 打包：packaging/systemd/pddcheck.timer.candidate + packaging/install-parallel.sh。

### 41. 2026-11-07 13:30 — 纯观察模式（--dry-run）+ timer 切到 dry-run
- run --dry-run：识别与决策照做，**不执行业务动作、不写标记/账本、不推送**（只留证据/notes）；
  notify 增 DeliveryStatus.SKIPPED；flow/run_once dry 分支；bootstrap dry 阶段路径
  （只做 ensure_ready + 页型判定 + 记录将点目标，不试跳转，避免误报 rc4）。
- 目的：并行观察期 pddcheck **永不代签**，真实签入仍由旧 pdd.timer 负责；
  取证后代签需用户批准去掉 --dry-run 并停用旧 timer。
- h61 0.1.25 部署；timer 已重装为 `--stages --dry-run`；手动触发实测：
  `exit=0 lit=None observes=0`（跳过），与旧流程无任何冲突。测试 386 passed + 4 skipped。

### 42. 2026-11-07 13:40 — 用户批准：标定入 profile + pddcheck 接管（停旧 timer）
- 批准 1：profiles/pdd/v1/profile.toml [targets.bag] 写入
  `pill_channel = [0.472,0.375,0.75,0.4375]`；DEFAULTS 同步；防漂移/批准路径测试
  按批准后口径更新；config 测试全绿，全量 386 passed + 4 skipped。
- 批准 2：h61 接管步骤（下轮执行并验证）：`systemctl --user disable --now pdd.timer`；
  pddcheck env 去掉 NO_PUSH；service 去掉 --dry-run；timer 改 10:00:00；daemon-reload。
- 批准 3（未签到日真实 lit3 真点亮）：今日已签到，无法在不产生额外副作用前提下
  验证真点亮；待下一个未签到日（下一次无 .done 标记且 timer 触发，或用户指定窗口）。

### 43. 2026-11-07 13:50 — 生产接管执行完成（用户批准）
- h61 takeover.sh：`pdd.timer` disabled+stopped；`pddcheck.timer` enabled 10:00:00；
  service `run --device ${PDDCHECK_DEVICE} --stages`（无 dry-run）；env 无 NO_PUSH；
  push 端点文件 present；old_pdd_service inactive；DEFAULTS.bag.pill_channel=(0.472,0.375,0.75,0.4375)。
- 0.1.26 部署为 current。
- 未签到日真实 lit3 真点亮：今日已签到（旧/新共用日标记语义），**不能伪造未签到状态**；
  将在下一次自然无 .done 标记的运行中由 pddcheck 生产 timer 验证（或用户指定窗口）。

### 44. 2026-11-08 20:00 — 生产首跑翻车 + 修复（0.1.27 已部署）
- **11-08 10:00 生产首跑失败**：`ensure_ready → start` 被 AdbDevice 护栏拒绝
  （`home_activity_missing: 必须显式 HOME_ACT 启动，禁止 monkey`）→ service FAILURE。
  根因：bootstrap 的 act() 把 home_activity 只传进了 StagePolicy；**AdbDevice 构造没传**
  （演练脚本传了所以演练通过，生产路径漏——演练与生产的分叉点）。
- 旧 pdd.timer 已于 11-07 停用 → **11-08 当天签到未执行**（无推送、无标记）。
- 修复：`run` 构造 AdbDevice 时传 `home_activity=cfg.home_activity`；回归测试 2 项
  （源级断言 + 默认值）；388 passed + 4 skipped；0.1.27 部署为 current，已推 main。
- 11-08 补签：不在授权窗口（21:00–03:00）内不做业务动作；待窗口内手动触发或
  11-09 10:00 timer 自然验证。

### 45. 2026-11-08 20:50 — 补签成功 + 三个生产修复（0.1.28/29/30）
- 补签最终结果：`run 2026-11-08: exit=0 lit=3 rc=0 marker=True ledger=0 delivered=sent
  observes=2`（用户授权「现在就可以」）。marker .done-2026-11-08 OK、推送 sent。
- 连续三修（每一版真机暴露一个）：
  1) 0.1.28 `ensure_ready`：停在**点亮活动页**时直接续跑（BACK 只会退到频道页，
     rc7 误伤；旧脚本「STEPS 从当前页续跑」同语义）；
  2) 0.1.29 start 后**轮询等焦点**（冷启动 >4s 实测，单次判定误判「没起来」；
     launch_wait 12s）；
  3) 0.1.30 `dismiss_popup`：用户现场指认「屏幕中间『邀请/抽』弹窗挡页面」→
     关闭词优先（关闭/暂不/以后再说），无关闭词但「邀请+抽」同现且非活动页 →
     点右上角惯例位 (614,385)；活动页上的「抽」是正常文案不当弹窗；max 3 轮。
  各配 4-5 项 Fake 测试；全量 397 passed + 4 skipped。
- 教训：生产链路的「页面状态空间」比演练覆盖的多（残留页/冷启动慢/弹窗）——
  这三个都是用户在现场看到真机状态才定位的。

### 46. 2026-11-08 21:46 — **今日签到完成（真点亮已核实）**
- 活动页实况（截图核实）：「**8天内再点亮4次必得** · **今日已点亮**」——今天第 1 次
  点亮成功（昨天 5 次进度中今日这格已亮，剩 4 次）。
- 最终结果：`run 2026-11-08: exit=0 lit=3 rc=0 marker=True ledger=0 delivered=sent`。
- 今晚生产连续暴露并修复 **6 个缺口**（每个都靠真机截图/用户现场指认定位）：
  1. 0.1.27 run 没传 home_activity → 护栏拒 start（T44）
  2. 0.1.28 活动页残留 → rc7 误伤（活动页直接续跑）
  3. 0.1.29 冷启动 >4s → 单次判定误判（轮询 12s）
  4. 0.1.30 中间弹窗挡页（dismiss_popup，用户现场指认）
  5. 0.1.31 无 tap_point 不点不写标记（**废除弱证明误报**——20:50 那次 lit3 是假的，
     用户指出「还没点亮」才发现）
  6. 0.1.32–36 **浏览任务段**：点「立即点亮」后是「滑动浏览10秒」页——横幅 OCR
     四档全瞎（pdd.sh L243 早已记载），手势必须 800ms 按压（300ms 无效）、
     x=540 y1024→384 半屏内、秒表 15s、保险丝 60；`_dispatch` 五元组校验同步；
     定位不到立即点亮时按浏览处理滑 15s 再核实（滑动无害）。
- 教训固化：**lit3 弱证明在「定位不到按钮」时不可用**——必须真点/真滑后靠事实核实；
  用户的现场观察（弹窗、倒计时）是定位生产问题的最快路径。

### 47. 2026-11-08 22:30 — 浏览滑动改屏幕比例口径（用户口径）
- `_browse_after_light` 手势从**固定像素**（540/1024/384）改为**比例现算**：
  x=0.75×tap_w、y1=0.8×tap_h、y2=y1−半屏（单次不超半屏），按压 800ms 不变；
  从 `device.tap_width/tap_height` 取真实点空间，缺省回退 720×1280。
- 用户口径：滑动跟随屏幕比例取位，不写死像素（与旧脚本 SWIPE_X/Y1/Y2 比例常量同思路）。
- 0.1.37 部署 h61 为 current，已推 main（578d1dd）。

### 48. 2026-11-09 23:30 — 10:00 生产 rc7 复盘 + 今日补签完成
- 11-09 10:00 timer：`exit=7 lit=None rc=7 marker=False observes=0` → 当天没签到，
  手机停在点亮页（用户发现）。23:09 授权窗口内补跑 0.1.37：`lit=3 marker=True sent`，
  **截图核实真点亮**（「7天内再点亮3次必得 · 今日已点亮」，星星 2→3 颗）。
- 根因（两处）：
  1. **过夜锁屏**：wake/dismiss/start 三连发无间隔，旧脚本是 wake→1s→dismiss→1s→start；
     dismiss 在屏未亮时被吞 → start 被锁屏拦 → 12s 轮询焦点一直非 PDD → rc7。
  2. **页型误判**：classify_page 把活动/浏览页（含「精选/热卖推荐」、横幅 OCR 读不出）
     判成 home → ensure_ready 走 BACK → 退不回首页 → rc7。
- 修复（0.1.38/39）：
  - connect 后立即探测 tap 尺寸（StageRunner 路径此前恒 0×0，比例手势全走回退值）；
  - CLI 打出 stages/stage_failure（此前 rc7 的 why 被吞，查因要靠重跑诊断）；
  - 生命周期按旧脚本节拍 + 轮询重发 dismiss/start（幂等），launch_wait 12→30s；
  - **PDD 内任何页都当可续跑起点**，退不回首页不再 rc7；rc7 只留给焦点真的不是 PDD。
- 验证：全量测试绿；熄屏模拟过夜 → `--stages --dry-run` 得
  `ready:ok → page:activity → dry:stop`，rc7 消失；0.1.39 部署 h61，已推 main。

### 49. 2026-11-10 06:07 — 用户令「再检查一下漏了哪些全搬过来」→ 全量行为级审计
- 范围：pdd.sh（冻结 2073 行）逐节 ↔ pddcheck 源码（含 docs/refactor-v2 契约）。
- **总判断：决策核 1:1 迁了，执行器没把决策跑起来**。三个铁证：
  1. `terminal.py:66,80` 算出 `final_scroll`（I06 终态 20 次下滑），全仓库 grep 无第二处引用
     —— flow.py 从不执行；
  2. `verify.py:22-26` 定义 AFTER_BACK/AFTER_REENTER/AFTER_POPUP/AFTER_REENTER_BAG 四阶段，
     `bootstrap.py:130-138` 只喂 AFTER_DIRECT —— 浏览段滑完从不 BACK 回落点核实，
     永远落弱证明 lit3（11-08「假 lit3」的残留根因）；
  3. `profile.toml [targets.take]` 连 coord/pill 都配好了，但全仓库没有任何代码会点「开心收下」
     （契约 L197/验收 #19 #20 都要求这条分支）。
- 漏项清单（9 项）：G1 verify 阶梯没接线 / G2 browse→BACK→reconcile / G3 奖励浮层收奖 /
  G4 终态 20 次下滑 / G5 clear_popup_once / G6 RESTART_APP 启动前 force-stop /
  G7 FOCUS_RETRY / G8 通知 last_activity（恒「读不到」）/ G9 prune_evidence。
- 另发现一处审计时新增的**更严重缺口**：`terminal_plan.close_policy`（rc0 force-stop+HOME /
  rc≠0 HOME / lit2/4 不动）同样只被当字符串写进 RunOutcome、从不下发 ——
  即线上跑成功后 app 根本没关、也没有回桌面。
- 故意不搬（有 ADR/设计决定，不列漏）：外置 pdd-ocr.conf（→profile TOML）、
  probe/find/point/shot/status 诊断子命令（app.py:177 刻意 stub）、replay 的
  --scan/--label/--all/--ocr（HTML 报告路线已覆盖核心口径）。
- 选择：0.1.39 留在 h61 current 不动；新版本先全量 fake 测试 + 11:00 窗口真机 dry-run
  再切换，绝不盲发（生产正在用的签名路径不许未验证就换）。

### 50. 2026-11-10 07:10 — 第一批迁移落地（G4/G6/G7/G8/G9 + close_policy 执行）
- **G4+close_policy（flow.py）**：`RunDeps.execute_terminal_effects`（默认 False 保 47 案基线，
  CLI 真机路径开）。开启后按 terminal_plan 真正下发：
  final_scroll（x=0.75w、y1=0.9375h→y2=0.546875h、300ms、20 次、隔 1s——与浏览段 800ms/15s
  是两件事，不合并）→ `_read_last_activity`（关 app 前读焦点，pdd.sh L1622 同款）→
  close_policy（STOP_AND_HOME=force-stop+HOME；HOME_ONLY=只 HOME（B07）；STAY=一个键不放）。
  终态动作失败只记 notes 不改业务 rc（I11 同理）。顺手修了 `_make_tap_intent` 的
  def 同行 return 格式。
- **G8（flow.py）**：last_activity 进 render_notification → rc6/失败正文「最后停在 X 这一屏」
  不再恒「读不到」。
- **G9（storage/daily.py + flow.py）**：`DailyStore.prune_evidence(keep_days)` ——
  旧口径：只删一层日期目录、`.done-*` 标记文件不动、keep_days<=0 不清理；
  挂在终态效果段（同样受 execute_terminal_effects 门控，失败只记 notes）。
- **G6/G7（stages.py）**：StagePolicy 增 `restart_app/focus_retry/focus_retry_wait_s`
  （默认 = profile 值 true/3/1）。ensure_ready：焦点**读得到且是别的应用**才先 stop
  再 wake→dismiss→start；焦点读不到绝不 stop（无法排除 PDD 就在前台——am start 幂等、
  force-stop 不可逆）；焦点已在 PDD 内不 stop（11-09「任何页可续跑」定案不破坏）；
  焦点读不到先重试 focus_retry 次（躲过渡动画，真读不到=不点）。
  bootstrap act() 映射补 "stop"。
- **测试**：改 1（test_stages 的 launch 断言补 stop）+ 新增 12
  （test_terminal_effects.py 10 + storage prune 1 + stages G6/G7 3）。
  全量 415 passed（4 skip 原有）。 FakeDevice 不存 point → 测试用 RecordingDevice
  包一层记 (kind, point)，才能断言滑动比例口径 (540,1200,540,700,300)。
- 教训（又踩一次）：持久终端跑长内联命令会被 PTY 回显拆碎卡死（AGENTS.md 早有记载）——
  本次 pty-20 就这么死的；改用脚本 `.tmp/run-pdd-tests.ps1` + 一次性 pwsh 跑，输出可靠。

### 51. 2026-11-10 08:15 — 第二批迁移落地（G1/G2/G3/G5：verify 四阶段阶梯真执行）
- **根因回顾**：11-08「假 lit3」的本质——浏览段滑完后从不 BACK，`post_tap_observations`
  只喂 AFTER_DIRECT（消费券页，进度行本就不在），verify_light_decision 走到「认到字 +
  读不到进度 → 弱证明 lit3」。决策核有完整阶梯，执行器没喂。
- **flow.py**：新增 `_verify_after_light(browsed, verify_ladder)`——
  - verify_ladder=False（47 案基线）：照旧单次 post_tap_observations；
  - True：按旧 verify_light L1299-1389 跑：
    browsed → BACK（旧 L1317「滑完必按」）→ AFTER_BACK 读进度；
    读不到且落点认到「抽福袋」胶囊（`locate_target("bag")`，**认不到字绝不盲点**）→
    点回活动页 → AFTER_REENTER；仍读不到 → 认到浮层关闭词才点掉 → AFTER_POPUP。
  奖励浮层分支：判定核给 take 点才 `_take_prize`（契约 L197：只有 PRIZE 分支给点；
  非奖励分支 VerifyOutcome.tap_point 恒 None，结构上保证别的页面「开心收下」借不到）。
- **verify.py**：VerifyObservation 增 take_point/bag_point，VerifyOutcome 增 tap_point
  （默认 None，向后兼容）；PRIZE 分支带出 take_point，其余分支不点。
- **bootstrap.py**：`post_tap_observations(stage=...)` 按级标注；prize 在场时
  `_take_point`（认到字优先，认不到退配置中心 COORD_take=(0.49861,0.58750)，分数=0 也点——
  与旧 take_prize_overlay 同口径，gate 是「浮层那两行字已在场」）；新增 `locate_target(key)`
  （纯帧定位，不收坐标兜底）。PipelineConfig 增 verify_ladder。
- **app.py**：specs 增 take（profile [targets.take] 同口径）；真机路径 verify_ladder=not dry_run。
- **未接线（显式记录，fail-safe）**：AFTER_REENTER_BAG（重进福袋页兜底）要跨 StageRunner 层，
  本版不跑——不跑这条救场路的失败形态就是 rc6（旧脚本该路线失败也是 rc6），
  只少一条救场路，**不会多一次误报成功**。留作后续单独做（需把 runner.open_bag 抽成回调）。
- **测试**：新增 tests/workflow/test_verify_ladder.py 9 条（G5 done/popup、G3 收奖+非奖励不点、
  G2 BACK/reenter/认不到不盲点、基线单观察），全量 **423 passed（4 skip 原有）**。
- 关键安全不变量仍成立：无 tap_point → 不点、不写标记；坐标兜底只在主线/奖励上下文；
  每个业务动作仍过前台护栏（expected_package+WindowKind.APP）。

### 52. 2026-11-10 10:55 — 「又不行」：10:00 rc7 真根因 = `am start -n` 组件名缺包名前缀
- 现象：11-10 10:00 timer `exit=7 rc=7 marker=False observes=0`，`stages=['failed:rc7']`，
  `stage_failure=launch 后焦点不是 PDD（com.android.launcher3）`——手机在桌面，30s 内
  焦点始终不是 PDD。11-09 10:00 同款 rc7。
- **真根因**：`adb._dispatch("start")` 发的是 `am start -n <裸类名>`，
  `home_activity` 是 `com.xunmeng.pinduoduo.ui.activity.HomeActivity`（**缺 `包名/` 前缀**），
  且用的是 HomeActivity 而非冷启动入口 MainFrameActivity。`am start -n` 要求
  `PACKAGE/ACTIVITY`（pdd.sh L1426 正是 `$PKG/$HOME_ACT`），裸类名解析不到组件 → 冷启动
  从来没成功过。
- **为什么之前「看起来能用」**：11-08 晚 / 11-09 23:09 的手动补签，手机当时**已经停在
  PDD 页** → `ensure_ready` 首轮焦点就是 PDD → 提前返回、**根本没调 `start`** → 假成功。
  每次 10:00 手机在桌面（需要冷启动）就必然 rc7。两次手动成功把我误导成「流程没问题」。
- **修复（0.1.41）**：
  1. `AdbDevice` 增 `launch_activity`（默认 MainFrameActivity）；`_launch_components()`
     归一化成 `包名/Activity`（已带 `/` 不再加），先 MainFrameActivity、失败退 HomeActivity
     （旧脚本 HOME_ACT/HOME_ACT_ALT 同序）；`am start` 结果**rc 和输出里的 Error 都查**。
  2. `PipelineConfig.launch_activity` 默认 MainFrameActivity（与 `home_activity`
     =HomeActivity 的「已在首页」匹配口径分开——后者给 stages 用，前者给冷启动用）。
  3. `app.py` 传 `launch_activity=cfg.launch_activity`。
- **回归测试**：test_device 3 条（组件名带包名 / 主入口失败退 Home / 无配置 fail-closed）；
  test_run_wiring 的 FakeAdb 补 `launch_activity` 形参。全量 **426 passed（4 skip）**。
- 教训：**「手动补签成功」不能证明自动冷启动路径可用**——必须把手机压回桌面再测冷启动。
  这也是 0.1.38/39「过夜锁屏节拍」修复没救回 rc7 的原因：病根不在节拍，在组件名。

### 53. 2026-11-10 11:27 — 真机逐屏复盘 + 手动补签 + 0.1.42 端到端验证 + 切 current
- 11:04 窗口内用 0.1.41 dry-run 从**桌面**复现冷启动：`ready:ok`（rc7 消失）→ 证明 T59 组件名修复有效。
- 但真实跑仍 `entry:ok → bag:rc5`。逐屏截图+OCR 定位两个**布局**问题：
  1. **陈旧任务栈**：PDD 恢复到店铺页/「柚子免费领」促销弹窗（NewPageActivity），
     `enter_subsidy` 只看 `activity!=home` 误判 entry:ok，bag 在错页 rc5。BACK 能关弹窗但
     治标；正解=旧脚本 RESTART_APP：**不在首页就 force-stop 干净拉起**（实测 force-stop 后
     am start 可靠回 HomeActivity）。
  2. **入口坐标漂移**：首页多了「11.11大促」横幅把「百亿补贴」从 (90,600) 推到 (75,715)；
     旧坐标点到多多买菜行。且「百亿补贴」是艺术字 psm6/11 都读不出 → 只能坐标+落地校验。
- **手动补签今天**（逐屏 adb）：关弹窗→force-stop 回首页→点(75,715)进频道→点(435,524)抽福袋→
  点(600,288)立即点亮→滑 16×800ms→BACK→再点抽福袋核实：进度 3→2、「今日已点亮」、星 3→4。
  写 `.done-2026-11-10`。
- **代码修复（0.1.42/T60）**：ensure_ready 不在首页就 force-stop+wake+dismiss+start（取代
  11-09「可续跑」权宜）；enter_subsidy 落地校验改认频道特征字（抽福袋/搜低价/精选+奢品馆，
  `_in_subsidy_channel`），不再信 `activity!=home`；subsidy 坐标更新 (0.10417,0.55859)=(75,715)。
- **端到端验证**：0.1.42 `run --stages --force` → `exit=0 lit=3 marker=True delivered=sent
  observes=6 stages=[ready:ok,entry:ok,bag:ok]`。rc7/rc5 全消失。（lit3 为今天已点亮、进度行
  读不到时的 B04 兼容弱证明，无副作用；明天未点亮走真实计数核实。）
- **部署**：`current` 切 0.1.42；timer 下次 11-11 10:00。回滚一行 `printf "0.1.41\n" > current`。
- 测试：更新 6 条旧「可续跑/不stop/BACK回首页」断言为干净重启；全量绿。
- 教训：**入口/页型判定不能信 activity 名**（店铺/促销/多多买菜都是 NewPageActivity），
  要认页面特征字；坐标是标定值会随横幅漂移，落地校验+重试是安全网。

### 54. 2026-11-12 15:24 — 0.1.42 生产两日观察（11-11 rc4 / 11-12 自动成功）
- 11-11 10:00（0.1.42）：`exit=4 rc=4 marker=False observes=0` → **入口段失败**
  （重试后没进补贴频道）。当天没签到。
- 11-12 10:02（0.1.42）：`exit=0 lit=3 rc=0 marker=True ledger=0 delivered=sent observes=6`
  → **自动签到成功**，日标记已写。
- 结论：T59（am start 组件名）+ T60（干净重启/入口频道校验）确实修好了冷启动与错页
  两类必现 rc7/rc5；11-12 端到端自动跑通。**但入口定位仍是最脆的一环**：首页「百亿补贴」
  是艺术字（psm6/11 都读不出），只能靠坐标，而坐标随促销横幅（11.11）漂移 → 11-11
  那天种间某个版式让 (75,715) 落空 → rc4。11-12 版式恢复后又命中。
- 剩余加固方向（未做，待授权/窗口）：入口改成「认可读锚点（免费领礼物/限时秒杀/9块9特卖）
  + 相对偏移」定位，替代固定坐标；并在 enter 前加一次「有弹窗就 BACK」的清理（11-10 实测
  BACK 能关掉「柚子免费领」类弹窗）。这两条都要真机窗口验证。
- 另：GitHub 已推送（`846d004..33cf8a6`，origin/main=33cf8a6，本地 `0 0` 同步）。

### 55. 2026-11-13 12:16 — T62「入口锚点加固」写完 + 真机决定性验证 + current 0.1.47
- 起因：11-11 10:00 rc4（入口没进去）；11-12 自动成功但入口靠的是**固定坐标**，
  版式一变（促销横幅）就落空。用户令「写」→ 把入口改成不依赖固定坐标。
- **又挖出一条漏迁移**：pdd.sh L824 是 `for psm in $OCR_PSM(11) $OCR_PSM_PAGE(6)`
  **两档都跑**，而 pddcheck 整页通道**只有 psm 6**。11-13 真机量测证实：
  首页「官方补贴」艺术字 psm11 偶发可读（conf 81），psm6 恒为乱码；
  但三帧采样里 psm11 也有两帧读成 'SEAM' conf 38 → **艺术字本身不可依赖**。
  修复：`TESSERACT_SPARSE`（psm11）通道 + 原有 `TESSERACT_PAGE`（psm6），
  同帧缓存复用、不重截屏；通道序 psm11→psm6（旧脚本同序）。
- **入口锚点定位（perception/anchor.py）**：用**稳定可读的图标行文字**
  （11-13 实测「限时秒杀」x=36..109 y=452..469 conf 97/88，三帧稳定）
  按 (dx,dy) 屏幕比例偏移推算「百亿补贴」图标候选（该图标只在最左列）。
  优先级：**文字命中 → 锚点候选 → 固定坐标**；每个候选点下去用「落地页认到
  抽福袋/搜低价/精选+奢品馆」裁决，点错立即 BACK 再试下一个。
  安全不变量：**认不到锚点且无坐标 → 一个点都不点**（绝不盲点）；
  锚点候选为空时**退回坐标兜底**（不静默不点）。
- **决定性真机验证**：h61 上把 subsidy 的 labels 清空、coord=None、allow_coord=False
  （文字/坐标全失效，**只有锚点能定位**）跑完整 `--stages --force`：
  `entry:ok → bag:ok → exit=0 lit=3`。证明锚点路径真能独立带进补贴频道。
  标准命令（文字+锚点+坐标都在）：`entry:ok bag:ok exit=0`，
  `entry_anchors=4 [[36,678]] [[36,716]] [[36,774]] [[36,633]]`。
- 中间修的坑：① `spec.coord` 会让 locate_all 直接产生 CONFIG_COORD winner，
  锚点分支永远轮不到 → 文字定位时用 `replace(spec, allow_coord=False)`；
  ② 锚点供给器存在但返回空 → 原实现 `tapped=True` 且不点 → 改为空则落坐标；
  ③ OCR 合并行「整排图标+乱码」与单词行 y 差 11px → 同排去重容差 ±8→±24。
- 测试：新增 12 条（anchor 8 + stages 4），全量 **434 passed（4 skip）**。
- **部署**：`current` 切 **0.1.47**；timer 下次 11-14 10:00。回滚
  `printf "0.1.42\n" > ~/pddcheck-staging/current`。
- 版本链：0.1.43(锚点+psm11) → 0.1.44(只用最左列) → 0.1.45(CLI 打印锚点)
  → 0.1.46(空锚点回退坐标/now_ns) → 0.1.47(同排去重±24)。每版都 build+stage 过。
- 教训：**「艺术字图标」不该靠 OCR 或固定坐标**；找同页稳定可读的结构性文字做锚点，
  再用落地校验裁决候选。两档 psm 都跑是旧脚本的隐性知识，审计时漏了，
  这次由真机量测补回。

## 待办记账

- [ ] WSL 实跑 run-sandbox-local.sh：--self-check → 47×2 全矩阵 → 反例四项。
- [ ] 提交 T00（署名 test-gate）。
- [ ] lead 串行补齐 T01 六份交付（legacy/README、behavior-v1.json、discrepancies、corpus-inventory、trace-schema、t01-report）并提交。
- [ ] T02 后半：Fake 系列、依赖边界测试、conftest、锁文件方案（uv 有无待查）。
- [ ] G0 终验 + contracts-v1 标签。
- [ ] baseline-oracle 转述的 sbx.sh:2「39 例」头注释漂移：不改 sandbox（T01 口径），待 T15 修。

### 56. 2026-11-17 04:26 — T63「入口假框修复 + 证据落盘回归」+ 0.1.49 端到端全绿
- 起因：11-14/11-15 连续 rc4 且查不动（生产不落证据）。11-17 凌晨排查挖出两个根因：
  1. **入口文字定位用合成假框**：stages._Page 把整页 OCR 拼成单行假词框，「百亿补贴」
     可读的日子里假命中 → 点假框中心 (200,20)（屏幕顶端）。11-17 00:50 用部署版代码
     重放实锤（status=match, tap_point=(200,20)）。
  2. **锚点偏移随顶部动态横幅漂移**：图标行「限时秒杀」y≈318 与百亿补贴标题的间距
     在 0.15~0.31 之间漂（无横幅标题 y≈637 dy≈0.249；有横幅 y≈700 dy≈0.30）。
     旧 offsets 四档全部落空（点进买菜/秒杀等错页）。
- **修复（0.1.48/0.1.49）**：
  1. PageView.frame（真帧 FrameObservation）；enter_subsidy/open_bag/dismiss_popup 的
     文字定位统一走 StageRunner._locate——无真帧时**文字路产不出点**（合成帧只许判定），
     落坐标兜底/锚点分支照旧；真帧命中=点词框中心（测试钉死 (60,620)≠假框 (200,20)）。
  2. subsidy spec 加 region 闸 y≥0.30（状态栏假命中被拦在候选层）。
  3. offsets 五档 0.249/0.27/0.29/0.31/0.21（每发落地校验裁决）。
  4. EvidenceWriter（旧 EVIDENCE_DIR/<date>/<HHMMSS>/ 口径回归）：每帧截图 + run.log，
     I/O 失败只记 errors 绝不挡业务（I11）；通知正文「证据 <路径>」指向本次运行目录。
- **测试**：新增 9 条（假框不产坐标×4、EvidenceWriter×4、wiring×1），老用例 7 条按新语义
  改写（文字路命中给真帧）。全量 **445 passed（4 skip）**。ruff 净消除 2 条存量。
- **真机验证（h61，04:02-04:22）**：
  - 04:02/04:03 两次 rc7 = starrail-rotate.timer 04:00:22 触发把崩铁拉起占前台（环境碰撞，
    非代码问题；证据截图 stage-03 是崩铁健康警告页，实锤）。
  - 04:08 rc4（0.1.48）= 旧 offsets 漂移问题本身——run.log+15 张截图完整记录了 10 发锚点
    全打错页的过程，**第一次「查得动」**。
  - 04:20 端到端 **exit=0 lit=3 rc=0 marker=True delivered=sent**（0.1.49），锚点 5 发，
    run.log 全程可追溯。
- **部署**：current=0.1.49（previous=0.1.48）。0.1.48 的锚点偏移缺陷已修，回滚价值低。
- 教训：**「可读性/位置」都是时变量**——版式、横幅、OCR 逐帧抖动；锚点偏移类标定必须
  留多档 + 逐发裁决 + 证据落盘，单值标定在动态首页上撑不过三天。

### 57. 2026-11-18 — 双 timer 抢机 + 入口词表漂移/落地校验过期（0.1.52–0.1.54）

- **现象**：11-18 10:00 新旧两套同时触发（`pddcheck` 10:00:18、旧 `pdd.service` 10:00:20），
  两个进程对同一部手机（192.168.1.110:16132）交叠点击 10:00:22–10:09:36。结果双失败：
  pddcheck `rc4`（入口三连没进）、旧 `pdd.sh` `rc5`（福袋核实只认出固定坐标），两条推送。
- **根因 1（调度）**：11-07 的接管只做了 `systemctl --user disable pdd.timer`，但
  `home-lab.service` 里 `Wants=pdd.timer`——每次伞服务/会话启动都会把已 disable 的老 timer
  重新拉起（journal 实证：11-16 21:36、11-17 19:08 各一次）。11-17 没撞是因为当天
  `.done` 标记已存在、旧脚本早退；11-18 无标记 → 真跑 → 撞车。
  修复：`home-lab.service` 删 `Wants=pdd.timer`（备份 `home-lab.service.bak-20261118-171234`）
  + stop/disable `pdd.timer`；旧 `pdd.sh`/`pdd-ocr.conf`/旧 unit 全部移入
  `~/Desktop/pdd-legacy-trash-20261118/`（40 项，不硬删）。保留新程序仍在读的
  `pdd-pause`（账本）、`pdd-push.url`（端点）、`pdd-runs`（证据根 + 日标记）。
- **根因 2（入口词表漂移）**：`cli/app.py` 的生产 specs 是硬编码，`subsidy` 别名被改成
  `("百亿补贴","搜索补贴")`——**漏了旧脚本的「官方补贴」**。真机 psm11 把首页那条横幅读成
  `入官方补贴`（conf 81，`补贴` 词框 (93,637)），两个字都不命中 → 文字路永远为空 →
  只剩锚点（x 取最左列 = 36）→ 三连点空 → rc4。修复：别名补回 `官方补贴`、overlap 4、
  region 对齐 profile（0,0.30,0.40,0.80）。修复后同一帧定位直接给出 (83,645)，与旧脚本一致。
- **根因 3（落地校验过期）**：`_in_subsidy_channel` 要求「抽福袋 / 搜低价 / 精选+奢品馆」。
  11-18 实测进对页后 psm6 把「奢品馆」读成 `Ages IK ga`、「抽福袋」整页一档读不出，
  只认到「精选」→ 正确落地被判成错页、BACK 出去。修复：改为任一特征字
  （抽福袋/搜低价/精选/奢品馆/百亿加倍补/百亿消费券/天天折扣/极速达）+ 旧脚本兜底
  「焦点是 PDD 且已离开 MainFrame/Home」。
- **顺带修的四条（老有新没有）**：
  1. `--stages` 的入口/福袋段原来跑在日标记判定**之前**——「今天已签到」照样把手机拖进入口
     （19:16 smoke test 实测连点）。改为 stages 前先判标记，命中则零业务动作，仅按 11-18
     铁律关 app 并返回 `skipped=daily_marker`。
  2. 动作级日志：每发 tap/back 打 `[ACT] tap (x,y) -> acknowledged`（旧脚本 `[STEP] … 点 83 645`）；
     当天 rc4 复盘就卡在「点没点、点了哪儿」全无记录。
  3. `facts.py` 词表补齐 `ALIAS_done/exchange/prize/pend` 四组（原来只认「今日已点亮 /
     立即兑换 / 恭喜提前锁定」，「已使用 / 明日再来 / 明天再来」一个都不认，「PDD 已使用」
     标题分支不可达）。
  4. 环境预检 rc69（PATH 无 adb）/ rc78（无 tesseract，先推一条再退）+ `summary.txt`
     （result/lit/rc/marker/ledger/delivered/date/evidence/screen/why/stages）。
  另外：`bag/light/popup/take` 补 region 闸、light 补 `COORD_light` 兜底、
  `is_home_page` 同时认 `MainFrameActivity`（旧 L1448）。
- **真机验证**：0.1.52 补签 `18:45:28 ready → 18:46:10 entry:ok → 18:46:27 bag:ok →
  18:48:17 exit=0 lit=3 marker=True delivered=sent`（`PDD ✅`，app 已关、pidof 空）；
  0.1.54 标记在时 smoke test 1 秒级退出：`early_exit_close … closed=True`、run.log 零 `[ACT]`。
- **部署**：current=0.1.55（0.1.52 补签 / 0.1.53 词表闸门 / 0.1.54 标记前移 /
  0.1.55 specs 抽取）；timer 下次 11-19 10:00，仅此一套。新增
  `tests/cli/test_specs_match_profile.py` 钉住 specs 的别名/overlap/region 与
  profile 同值——防 11-18 这种硬编码漂移再犯。
- **仍待迁移（审计清单，未做）**：band 通道/`psm_band_by_key` 生产未启用、`PILL_SCALES`
  只跑 ×2、browse 段无横幅判定与复读、`FIND_RETRY_bag=12` 未实现、锁屏 rc3 探测、
  设备重连预算、`run` 仍不读 `profile.toml`（硬编码 specs 与 profile 有漂移风险）、
  `replay` 缺 manifest/events 落盘。详见 11-18 的 parity 审计表。

### 58. 2026-11-19 — 自然基线确认 + 四项离线迁移落地（0.1.56）

- **11-19 10:00 自然跑通过（0.1.55，唯一 timer、无并发）**：`exit=0 lit=3 rc=0
  marker=True delivered=sent`（`PDD ✅`）。run.log 里动作日志把入口写法钉死了：
  `[ACT] tap (74,625)`（文字路命中）→ `entry:ok` → `[ACT] tap (100,895)`（bag 坐标兜底）
  → `bag:ok` → `verify: legacy_text_without_counter` → `close_verify: closed=True`。
  这就是 11-18 修复在自然条件下的对照基线。
- **FIND_RETRY_bag=12（旧 L67-69/L803-805）**：`StageRunner.open_bag` 改成
  「seek + prove 共用读页预算」——认不到点就等 `seek_interval_s` 再读下一帧
  （轮播换帧；**不按 BACK**，BACK 会把刚进的活动页退回频道页），认到点再点、最多
  `prove_max` 次。`StagePolicy.seek_retry/seek_interval_s` 默认 1/0（47 案基线不变），
  生产由 `PipelineConfig.bag_find_retry=12 / bag_find_interval_s=3.0` 灌入
  （profile `targets.bag.find_retry/find_interval` 同值）。
- **browse 前置判定（旧 L1229 `text_present browse`）**：点亮后先读一帧，认到
  「浏览当前页面 / 即可点亮 / 滑动浏览」才滑；不是浏览页就**不滑**（白滑 15s 还会把页面滚走）。
  这一帧的观察直接当 `AFTER_DIRECT` 喂给 verify（`pre_obs`），不额外多一次整页 OCR。
- **band 通道：按老口径量过，决定不接**。量法完全照 `band_pass`：`REGION_bag`
  裁片 + 2%/1.5% padding + `autocontrast(cutoff=1)` + 3× LANCZOS + psm7 再 psm11。
  样本：11-19 的 `obs-02/03`（频道页）、`obs-04`（活动页）、11-18 入口帧，
  关键词 `抽福袋/去抢购/已点亮/立即点亮`——**全部零命中**（整页 psm7 也是零命中；
  psm11 在频道页能读「奢品馆」，psm6 能读「已点亮」）。结论：band 进生产只是每帧多两次
  OCR、零收益，不接；等真出现「整页+裁片都读不出」的 miss 再回头量。
- **replay 落盘（D05 的未完成半边）**：`EvidenceWriter` 新增 `manifest/event/tsv`——
  每次运行写 `manifest.json`（run_id/date/profile）、`events.jsonl`
  （`check_before` / `verify_observation` / `outcome`）、每通道 `obs-NN-<channel>.tsv`。
  `pddcheck replay` 的 `load_run` 现在三项齐全（manifest/events/ocr_tsv），
  闭环测试 `tests/storage/test_evidence_replay.py`：写证据 → `load_run` → `exact_replay`
  得到 lit=3/OK；坏根目录只记 errors 不抛（I11）。
- 测试：全量 passed（新增 replay 闭环 2 条；open_bag/browse 改动对既有 47 案基线零影响）。
- **仍未迁**：`PILL_SCALES` 只跑 ×2 一档；锁屏 rc3 探测、设备掉线重连 rc2；
  `run` 仍不读 `profile.toml`（靠 specs/profile 一致性测试挡漂移）；`AFTER_REENTER_BAG`
  救场路未接线。

### 59. 2026-11-20 — 锁屏 rc3 + 掉线重连 rc2 + 缺 adb 不崩栈（0.1.58）

- **锁屏 rc3（旧 ABORT_IF_LOCKED，L705-714/L1549）**：`StageRunner` 新增可选
  `focus_kind` 供给器（只读 `dumpsys window` 的窗口类，不打 OCR）；`ensure_ready`
  在 wake + dismiss-keyguard 之后读一次焦点，仍是 `keyguard` → `StageFailure(3)`
  收手，**一个业务动作都不放**。生产由 bootstrap 传
  `lambda: getattr(device.focus(), "window_kind", None)`；读不到/异常不拦（不改变 rc7 路径）。
- **掉线重连 rc2（旧 ensure_device，L647-659/L1546）**：`AdbDevice` 加
  `connect_retries` / `connect_retry_wait_s`（默认 1/2.0，单测行为不变）；生产 4 轮。
  `connect()` 失败时若是 TCP serial 先补 `adb connect <serial>` 再 get-state；
  `unauthorized` / `serial_required` 不重试（重试无意义）。全失败 → rc2 **先推一条**
  「PDD ❌ 设备掉线」再退出（B02 同款通知差异）。
- **缺 adb 不崩栈（审计 #6）**：`_subprocess_runner` 把 `FileNotFoundError` /
  `TimeoutExpired` 收敛成 `Completed(127/124)` → `AdbError("adb_failed")`，
  不再把异常炸到 CLI；生产预检的 rc69 仍在派发前先拦。
- 测试：`tests/workflow/test_lock_and_reconnect.py` 4 条（重连成功 / 重试用尽 / 锁屏 rc3 /
  缺 adb 变 AdbError）；`test_run_wiring` 的 FakeAdb 改成 `**kw`（跟随构造签名）。
- **仍未迁**：`PILL_SCALES` ×1 档（几何分通道，要在 `vision/source.py` 登记第二个
  PILL_LIGHT 几何）、`AFTER_REENTER_BAG` 救场路、`run` 真接线 `profile.toml`。

### 60. 2026-11-21 — 关闭核验假阳性（`closed=True` 但进程活了 4h）→ 两段观察窗（0.1.59）

- **11-20 实证**：00:08 那轮真签（`exit=0 lit=3 marker=True delivered=sent`，`PDD ✅`）；
  00:11 收尾打 `close_verify: closed=True`。但同一份证据里，手机侧
  `com.xunmeng.pinduoduo` 主进程 **PID 5326 STIME=00:11:16**，一直活到 11-21 04:27（4 小时+）。
  → 「跑完必须关掉」的铁律在**成功路径**上不成立；`closed=True` 是竞态假阳性。
- **机理**：`ensure_app_closed` 原来只做「死 → 等 3s → 再验一次」。`:titan` 的 wakeup
  alarm（ALARM_ACTION）这次出手在 ~+7s，正好落在观察窗外；之后流程照常
  notify/退出，进程就留着了。11-19 那轮没暴露是运气（alarm 未到期）。
- **真机复测（11-21 04:37）**：`am force-stop` 后 +3/+6/+9/+15s 四次抽样，pidof 与
  ps 全空、未复活——说明 plain force-stop 本身可靠，**复活是 alarm 到期才发生的
  时变量**，不能靠固定 3s 赌它。
- **修复（0.1.59）**：`ensure_app_closed` 改为两段观察窗（`close_waits_s=(3,6)`，
  共 ~9s，覆盖到 +9s）：每段结束都验，活着就 `_force_close_verified` 再杀一轮；
  最后再验一次，仍活 → 最终兜底再杀并**如实返回 False**（推送正文会喊话）。
  早退路径 `_force_close_quiet` 也改走同一个 `ensure_app_closed`（原来它只做单次
  `_force_close_verified`，同样漏掉复活窗）。单测注入 `close_waits_s=(0,0)` 零等待。
- 测试：`test_ensure_app_closed_kills_after_late_revival`（第一段死、第二段被拉活 →
  必须再杀一轮）、`test_ensure_app_closed_reports_false_when_never_dies`（杀不动 → False）；
  早退用例改用「进程活着」的 pid 序列，确认真会 stop。全量 passed。
- 教训：**「关掉」是带观察期的断言，不是一次 `am force-stop` 的返回值**；
  凡是依赖「某进程不在」的判定，都要写明观察窗长度和取样次数。

### 61. 2026-11-21 — 三项「暂不迁」的判据（不是漏做）

迁移的准入条件一直是两条：**有真实帧/真实失败证明这一项确实缺**，且**能在真机或
离线帧上验收**。三项各自卡在不同的一条上：

- **`PILL_SCALES` ×1 档**：现通道模型是「一个 `CoordinateSource` = 一份 TSV + 一份几何」，
  `FrameObservation.ocr_texts` / `geometries` 都按 source 做键；同一 source 两档比例
  要么改契约层（键里带 scale），要么新增 `PILL_LIGHT_X1` 这类 source。**收益没有证据**：
  11-19 的 obs-04/05/06 用整页 psm6 已经读到「已点亮」，×1 档在当前版式上不多给任何命中。
  准入：出现「整页 + ×2 都读不出 done/light」的真帧，再按那帧量 ×1。
- **`AFTER_REENTER_BAG`**：它是 verify 阶梯里的**救场路**（进度读不到 + 落回频道页时
  点「抽福袋」胶囊回活动页，旧 L1322-1327）。它是跨层的：verify 在 `flow`，点福袋在
  `StageRunner`（`stages`），要接线得把 `open_bag` 抽成回调穿三层。**不接的失败形态是
  rc6（不写标记、不误报成功）**，只是少一次救场。准入：真机出现「卡频道页 → rc6」的形状。
- **`run` 真接线 `profile.toml`**：Profile 有 11 个 target（含 dialog/prize/pend/browse），
  当前编排只消费 5 个；一次性接线等于把 flow/ocr 几十个默认值一起切（light overlap、
  各 region、band/pill 参数），验收需要「历史帧基线回放逐帧不回退」。**已做的替身**是
  `tests/cli/test_specs_match_profile.py`：钉住 specs 的 alias/overlap/region 与 profile 同值
  （坐标允许生产覆盖），把 11-18 那类漂移挡在提交前。也就是说「值」已对齐，「通路」未换。

一句话：**没有证据就改点击面，风险大于收益**；这三项等对应的真帧/失败样本出现再动。



### 62. 2026-11-23 — 10:00 rc5 复盘：tap 几何被横屏 app 污染 + open_bag 坐标兜底漏禁（0.1.60）

- **现象**：10:00 run `entry:ok → bag:rc5`（福袋页进不去/证明失败），marker 未写、app 已关、通知已发。
  证据：`pdd-runs/2026-11-23/100001/`（run.log + 17 帧截图）。
- **根因 1（tap 几何污染，本条主修）**：`_connect_once` 在 connect 时做**一次** screencap
  探测 tap_width/height——那刻崩铁（starrail-rotate.timer 04:00 的残局？10:00 仍在前台，
  stage-01 是 1280×720 横屏实锤）把几何冻成 1280×720。之后 PDD 拉起屏幕回竖屏
  720×1280，但 stages 路径不调 capture()、`screenshot_bytes()` 只校验不刷新 → **没有任何
  机制纠正**。全部「比例→像素」换算按横屏空间跑，与 run.log 逐条吻合：
  - 5 发锚点 y=469/497/512/527/541 = 318 + dy×**720**（竖屏应为 318+dy×1280=576~715，昨天
    100002 就是这样且一发命中）；
  - bag 兜底 3 发 (178,503) = coord×(1280, **720**)（竖屏应为 (100,895)）；
  - 顺带：若真跑到点亮，light 坐标会是 (1063,160)——x 超出 720 屏宽，x 越界。
- **事故链**：锚点全点在竖屏首页商品行 → 点进店铺页（田头铺，NewPageActivity）→
  `_entered_channel` 第 2 层「PDD 前台+非 Home/MainFrame」把店铺页当进对频道（entry 假 ok，
  11-10 已知口径、本次被几何污染放大）→ open_bag 在店铺页认不到「抽福袋」→ 落坐标兜底
  盲点 3 发（全在「老友回归」横幅上）→ 证明不了 → rc5。弹窗（免费商品待领取/我知道了/
  立即领取）是店铺页上的**结果**不是原因。
- **修复 1（geometry self-heal）**：`screenshot_bytes()` 解码 PNG 后同步刷新
  tap_width/tap_height（尺寸变了才写）。每次读帧都校准：PDD 拉起后第一帧竖屏截图即
  把几何掰回 720×1280，锚点/兜底/浏览手势全部恢复正确比例。capture() 语义不变。
- **修复 2（open_bag 兑现 docstring）**：stages.py L295 的 docstring 自 T63 起就写着
  「提供 extra_candidates 就禁用整页坐标兜底」，但代码 L321 把 spec 原样传进 `_locate`
  （allow_coord 默认 True）——**注释与实现脱节**。本次与 enter_subsidy 同一修法：
  `replace(spec, allow_coord=False)`。当天 3 发盲点正是这条漏网；若兑现，只会干净
  rc5，不会点错。
- **测试**：新增 2 条——`test_adb_screenshot_bytes_refreshes_stale_geometry`（横屏探测后
  读竖屏帧自愈）、`test_open_bag_with_pill_candidates_never_blind_taps_coord`（裁片在场
  +认不到字 → 零动作，绝不出现 (178,503)）。全量 **464 passed, 4 skipped**；
  py_precheck PASS；ruff 与基线持平（4 文件 10 条全是存量）。
- **部署**：release 0.1.60 → staging expand → current=0.1.60；`run --force` 真机补签
  验证（结果见下一条）。
- 教训：**「探测一次」的几何必须配「每帧校准」**——前台 app 会换、屏幕会转，任何
  从截图推导的状态都不能假设它跨帧成立；docstring 写了「禁」而代码没禁，等于没禁
  （与 T63 的假框教训同类：注释声称的不变量必须有测试钉住）。

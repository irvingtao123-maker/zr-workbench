# 本机工作台 · 第六阶段

本目录是现有 macOS 部署的可构建源码。业务服务使用 Python 3.12、PostgreSQL 16 和本机私有套接字，前端在本地生成静态资源。云盘的同步与身份接入依赖仓库根目录的 Compose 服务。工作台地址为 `http://127.0.0.1:19312/`，云盘地址为 `https://localhost:19200/`。云盘管理员在本机按授权映射为经办人，本机管理员独立管理。

## 在隔离目录验证

在本目录执行。准备 Python 3.12 虚拟环境，安装 `requirements.lock` 所列直接依赖。使用与锁文件兼容的 Node.js 22 和 npm。新环境可指定 `ZR_PYTHON` 为虚拟环境解释器的绝对路径，或直接用该解释器替换下面的 `./db py`。

```sh
(cd frontend && npm ci --ignore-scripts --no-audit --no-fund && npm run build)
./db py release_manifest.py --build
./db py release_manifest.py --check
./db py regression_suite.py
./db py test_semantic.py
./db py test_cloud_archive.py
```

离线回归入口 `./db py regression_suite.py` 串行执行前端测试、构建一致性检查及后端隔离测试，覆盖 ZR-01 至 ZR-25。需要可执行的 `soffice` 生成合成旧版 Excel 流水。可通过环境变量 `ZR_BLANK_FORM_FIXTURE` 传入已确认清空的本机 Word 双表样张，缺省时仅跳过此项兼容性检查。测试失败或其他跳过会返回非零状态。该入口不会运行下方两条单独的专项验证，也不会代替页面验收。

申报和上传的回归见 `test_claim_safeguards.py`、`test_intake_archive.py`，跟进和底稿见 `test_workflow19.py`，角色、回款及备份见 `test_records19.py`、`test_disaster.py`，穿透凭证换版见 `test_trace_lifecycle.py`。前端回归在 `frontend/test/*.test.mjs`。旧回款缺付款人或收款人时，律师可在办理记录退回或撤回，经办人从最近一版选择“补证重报”，沿用原流水号，经独立复核后计入核对表。

构建会生成 `desk.js`、`cloud.js` 和本地发布清单。清单用于校验文件漂移。`test_disaster` 和 `test_builder_grants` 在临时目录启动独立的 PostgreSQL 16，使用合成数据验证备份恢复与分摊入账，要求本机具备 `/opt/homebrew/opt/postgresql@16/bin`。独立运行云盘测试仅验证读取权限。在私有副本上运行的全流程验收需要另行提供授权夹具，仓库不含真实快照和原始导入程序。

## 浏览器验收顺序

1. 登录本机工作台，新建空白验收项目，确认项目名称、案卷数和权限。服务账号能同步项目资料时，个人账号仍需单独核实目录权限。独立项目不显示其他项目的云盘入口。
2. 从“项目资料”上传脱敏合同、份额确认或转让依据及去账凭证。旧申报成品、手工台账、计息底稿留在项目外独立对照。上传跟进材料时可勾选仅本机解析。待自动处理结束，从“债权申报”逐笔核对。验收助手 `frontend/test/local-acceptance.mjs` 仅读取本机登录页面，先保存页面结果再比较答案。
3. 客户缺少匿名代号时，在“如何补充匿名客户代号”下载清单。仅用有依据的完整合同编号和稳定代号填写，再经上传入口补交。付款人需要流水单独支持，转让双方和起息依约核实。不同意见须留待核。
4. 在隔离项目测试经办人与复核律师。先核对分摊余额，提交后金额预留。退回后释放，复核通过后等正式台账与原件、份额、付款、费用和起息区间一致。全额受让的分次付款按对价分摊，支付给转让方，不能记为信托专户进账。部分或多次转让不自动确权。
5. 独立上传已核为空的适用表式。逐户导出复核版并回读正文和明细，比较到分。清空的成品表式仅供兼容性测试。用另一个浏览器会话验证撤权、任务和数据变动。不得使用实际律师身份模拟签核。

## 同一份源码离线复建

在本目录执行，使用与当前锁文件匹配的 npm 缓存。构建器不会下载缺少的包。缓存位于默认的 `~/.npm` 时可以省略环境变量。本次本机验证使用 Node.js 24 和 npm 11。

```sh
npm_config_cache="/填写本机已有的npm缓存目录" python3 -B cloud7/reproduce.py
```

构建器按白名单从当前工作树读取源码，在两个独立空目录分别执行离线依赖安装、前端构建、测试和发布校验。结束时删除临时目录。两个发布目录必须逐文件相同，清单中列出每个环境适配及来源。输出中的 `source_signature` 覆盖本次复建输入，`shared_sha256` 覆盖本地和发布包共用的业务与页面文件，`overlay_signature` 覆盖实际发布内容及清单。`workspace_assets_match` 比较工作树中预先生成的前端文件，未构建的干净目录会显示 false。复建不写暂存区，未提交的源码不会自动进入远程仓库。

`cloud7/local-preview.py --install` 为本机已有安装同步四份前端回归测试，复制前后分别运行测试。生产增量包排除测试文件。构建器静态检查子库升级脚本，主库不补建复核影子账号，已登记项目和预置空槽须匹配根项目。验收库带有复制过来的子库映射时停止。既有同名账号如角色、归属或启用状态不符，也会停止。各库独立提交，失败后应先核对每个库的版本。此验证不连接数据库、模型或云端，不代替线上验收。

## 部署主机上的配置

私有配置保存在仓库外。默认目录为 `~/Library/Application Support/ZRLocalPG`，目录权限设为 0700。配置文件由运行用户持有，使用普通文件、绝对路径和 0600 权限，不使用软链接或硬链接。密钥与脱敏名单分别管理，禁止提交至 Git。启动项仅传递白名单中的绝对路径。

| 环境变量 | 默认位置或作用 |
| --- | --- |
| `ZR_DEPLOYMENT` | 默认目录下的 `deployment.json`。未配置时阻止托管服务启动。 |
| `ZR_PRIVACY_RULES` | 默认目录下的 `privacy.json`。对象的 `names` 数组应含全部待遮盖姓名、异体字和别名。缺失或权限异常时暂停共享。 |
| `ZR_DEEPSEEK_KEY_FILE` | 默认目录下的 `deepseek.key`，仅含一行密钥。只在已获授权的部署配置。 |
| `ZR_CLOUD_HOME` | 默认使用仓库根目录下已忽略的 `.local`。连接其他部署时指定该部署的私有目录，需包含本机证书和已注册的专用登录回调。 |
| `ZR_OCR_ROOT` | 默认目录下的 `ocr`。需独立部署 `data/ocr-venv`、`data/ocr-models`，并核验默认目录下的转换模型与推理依赖。模型和缓存不随代码分发。 |

`deployment.json` 顶层为对象。按该主机的授权记录填写以下字段。

- `project_id` 为项目 UUID。`archive_root` 指向仓库外的原件父目录。`originals` 为其下允许读取的一级目录名数组。
- `private_exclusion` 为历史迁移使用的专属排除词，限 2 至 16 个汉字。内容变化会触发迁移摘要不一致。云盘桥接初始化还需要 `operator_login`、`initial_files`、`excluded_files`，分别指定经办人登录名和两类文件的核对基数。
- `trace` 为可选对象。启用时提供经核对的 `label`、`bank`、`report_label`、十进制字符串 `principal` 和按升序排列的正整数数组 `sequences`。可用 `supporting_files` 将相对路径映射到证据角色。导入调查报告另需仓库外绝对路径 `lead_report`、条数 `lead_count` 和日期 `report_date`。未配置追踪时不生成推测关联。

## 版本切换与恢复边界

1. 现有主机需核验私有配置、角色、套接字、云盘项目绑定、文件访问权限和备份。先在隔离恢复库验证。不能把这里的历史 SQL 文件按文件名顺序导入空库。`center_role.sql` 和 `hub_worker.sql` 需要在同一受控会话预设 `zr.project_id`。云盘模板应经 Python 入口加载。
2. 使用 `./db py schema_release.py --check` 核对现有库版本和结构。检查失败时停止切换，核对发布清单与历史排除词，禁止重写迁移摘要。未经确认不要对在用库执行迁移或覆盖既有服务。
3. 校验并完成切换后，使用 `./db py start.py` 启动，使用 `./db py ops_watch.py status` 查看状态。更换工作树需核对原启动项指向和端口占用，避免启动两套同步进程。
4. 隔离恢复将程序置于 `workspace`，原件置于同级 `originals`。恢复密钥、私有配置和模型需另行保管。历史格式应使用对应版本的工具还原，再在隔离环境验证。运行记录和验收报告只保留在私有目录。

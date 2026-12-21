# 本机工作台 · 第六阶段

本目录是现有 macOS 部署的可构建源码。业务服务使用 Python 3.12、PostgreSQL 16 和本机私有套接字，前端在本地生成静态资源。云盘的同步与身份接入依赖仓库根目录的 Compose 服务。工作台地址为 `http://127.0.0.1:19312/`，云盘地址为 `https://localhost:19200/`。云盘管理员在本机按授权映射为经办人，本机管理员独立管理。

## 在隔离目录验证

在本目录执行。准备 Python 3.12 虚拟环境，安装 `requirements.lock` 所列直接依赖。使用与锁文件兼容的 Node.js 22 和 npm。新环境可指定 `ZR_PYTHON` 为虚拟环境解释器的绝对路径，或直接用该解释器替换下面的 `./db py`。

```sh
(cd frontend && npm ci --ignore-scripts --no-audit --no-fund && npm run build)
./db py release_manifest.py --build
./db py release_manifest.py --check
./db py -m unittest support.test_support test_release_vectors test_local_boundaries test_cloud_boundaries test_deployment test_ops_watch
./db py test_semantic.py
./db py test_cloud_archive.py
./db py -m unittest test_disaster
```

构建会生成 `desk.js`、`cloud.js` 和本地发布清单。清单用于校验文件漂移。最后一项在临时目录启动独立的 PostgreSQL 16，使用合成数据验证备份和恢复，要求本机具备 `/opt/homebrew/opt/postgresql@16/bin`。独立运行云盘测试仅验证读取权限。在私有副本上运行的全流程验收需要另行提供授权夹具，仓库不含真实快照和原始导入程序。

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

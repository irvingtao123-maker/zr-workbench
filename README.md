# 中融工作台

日常开发使用本仓库的 [postgres-local](postgres-local/)。“项目工作台”通过 PostgreSQL 读写业务数据，OpenCloud 提供登录和文件管理。

| 要改的功能 | 源码入口 |
|---|---|
| 11 个模块的页面、导航和操作 | [frontend/src/desk](postgres-local/frontend/src/desk/) |
| 公共样式、产品投向桑基图 | [desk.css](postgres-local/desk.css)、[flow.js](postgres-local/flow.js) |
| 案卷上传、归档和云盘界面 | [07-archives.js](postgres-local/frontend/src/desk/07-archives.js)、[frontend/src/cloud](postgres-local/frontend/src/cloud/) |
| 后端接口与项目切换 | [service.py](postgres-local/service.py)、[unified.py](postgres-local/unified.py) |
| PostgreSQL 表结构与版本校验 | [schema.sql](postgres-local/schema.sql)、[schema_release.py](postgres-local/schema_release.py)及同目录业务 SQL |
| 本机网关与云盘容器 | [nginx.conf](nginx.conf)、[compose.yaml](compose.yaml) |
| 本地预览同步 | [local-preview.py](postgres-local/cloud7/local-preview.py) |
| 发布适配、需求与验收规范 | [cloud7](postgres-local/cloud7/)、[cloud8](postgres-local/cloud8/)、[openspec](openspec/) |

前端的 desk.js、cloud.js 由构建生成，修改对应的 src 源码。仓库顶层的 workbench 和 overlay 是协作试点历史代码，现用 11 个模块从上表入口开发。

## 本机复现与验收

主工作台运行在宿主机。Compose 负责云盘、集成服务与网关。需要本机 PostgreSQL 16、已配置的项目身份和私有目录。空仓库可做前端构建和合成测试，不能代替已授权的真实运行环境。

```sh
cd postgres-local
npm --prefix frontend ci
npm --prefix frontend run build
npm --prefix frontend run check
npm --prefix frontend test
python3 -B cloud7/build.py "$(mktemp -d)"
```

本机安装前先保留原程序副本，运行目录与源码目录分开。安装命令包含前端构建、后端业务代码、语法校验及运行清单重建。旧安装的原件位置仅在运行目录的私有配置 local_roots.py 中保存。私有配置、真实文件、验收答案均不得提交。核验必须用同一安装目录。

```sh
python3 -B cloud7/local-preview.py ../../postgres-local --install
python3 -B cloud7/local-preview.py ../../postgres-local
../../postgres-local/db py ops_watch.py restart
```

本机独立项目保留自己的原件，无云盘目录时不提供跳转。仅授权的项目负责人或管理员可授予复核律师访问权。使用独立律师账号完成复核。上传前确保材料已脱敏。通过界面选择试算截止日和计息规则，资料不足的保留待核。先封存页面结果，再打开申报对照数据。

## 开发与发布顺序

本机 PostgreSQL 工作台及本机云盘是开发、联调和测试环境，云服务器为正式使用环境。每次变更先完成本机代码修改、构建、权限和端到端测试，并核对业务数据与备份。测试通过后，将源码纳入 GitHub 版本管理并经过审查，再依据已验证的版本发布云服务器，部署后执行生产环境回归测试。生产数据库及云盘原件独立管理，发布代码时不得用测试数据覆盖生产数据。

产品投向页在仓库的 `postgres-local` 中开发。从仓库根目录运行 `python3 postgres-local/cloud7/local-preview.py ../postgres-local --install`，将仓库生成的界面部署到已有本机运行目录。省略 `--install` 可检查本地文件是否与仓库一致。发布构建直接使用同一份 desk.js、flow.js 和 desk.css。验收时两端选择“中融信托”主项目和经办人身份，云端只读核对，主动调查提交在本机验证。

本机统一登录从 `http://127.0.0.1:19312/` 自动跳转到 `https://localhost:19200/project-desk/`。专用 OIDC 回调与会话注销配置通过 `postgres-local/register_cloud_login.py install` 更新，网关使用本仓库的 `nginx.conf`。本机验收覆盖工作台和云盘双向退出、经办人越权拒绝与浏览器会话隔离。

## 云盘协作服务启动

需要 Docker Engine、支持可选 `env_file` 的 Compose v2、Python 3 和支持 `-addext` 的 OpenSSL。在仓库根目录执行：

```sh
python3 -B start-cloud.py
docker compose ps
```

脚本初始化 OpenCloud、注册工作台的 OIDC 客户端、生成本地证书，并启动网关、协作 API 和云盘三个服务。初始管理员密码保存在本机 `.local/accounts.json`，启动过程根据 OpenCloud 管理员的身份 ID 配置工作台首位管理员。在浏览器中使用前，核对并信任本次安装生成的 `.local/tls/localhost-leaf.crt`。默认端口仅对本机开放。[打开工作台](https://localhost:19200/project-desk/) · [打开管理后台](https://localhost:19200/project-desk/admin)

历史试点界面中，管理员可创建项目，在「账号与授权」为登录过的成员分配角色，再到「项目与成员」指定读写、只读或交件权限。新建实例如需使用「项目资料」，还要完成下述空间授权。暂停及再次启动同一实例使用 `docker compose stop`、`docker compose start`。

## 连接项目资料空间

本仓库使用 Compose 内的 OpenCloud 服务。服务账号代表工作台访问一个项目空间；律师、委托人等业务用户的查阅与交件权限由工作台按请求核验。初次启动只创建登录与运行环境，托管空间及服务授权由部署方配置。

1. **准备空间和账号。** 云盘管理员建立项目空间，向专用服务账号授予目标空间的必要读写权。后端通过 Graph 检查该账号的身份和可见项目空间，发现其他可见的项目空间时会拒绝连接。若只托管空间内的一个目录，请在空间根部创建该目录，并记录 WebDAV 返回的实际目录 ID。
2. **配置项目映射。** 在安装主机的私有目录 `.local/managed.env` 设置下列值。空间 ID、目录 ID 和账号 ID 均取自本次部署。工作台项目 ID 取自管理后台。修改后用 `docker compose up -d --force-recreate integration` 重新载入配置。

   | 变量 | 值 |
   | --- | --- |
   | `WORKBENCH_MANAGED_PROJECT` | 工作台项目 ID |
   | `WORKBENCH_MANAGED_SPACE` | OpenCloud 项目空间 ID |
   | `WORKBENCH_MANAGED_SERVICE_USER` | 专用账号的 Graph 用户 ID |
   | `WORKBENCH_MANAGED_ROOT`、`WORKBENCH_MANAGED_FOLDER_NAME` | 托管子目录时成对设置，分别为完整目录 ID 和目录名。托管整个空间时两项均省略。 |
   | `WORKBENCH_MANAGED_AUTO_ANALYZE` | 置为 `0` 可关闭托管空间的后台同步分析；产品调查页仍支持本地识别。 |

3. **登记托管绑定。** 部署负责人在业务库登记 `sync_bindings` 托管记录，使用 `managed-` 前缀的绑定 ID。记录关联实际项目、已登记的负责人、空间 ID 与根目录 ID，要求与上表一致。托管整个空间时，根目录 ID 为该空间的 ID。当前版本尚无面向管理员的托管绑定向导；普通空间同步接口创建的个人绑定不能用于此步骤。
4. **配置离线授权。** 由云盘管理员通过工作台所登记的 OIDC 客户端为专用账号完成授权，申请 `offline_access`。由部署负责人通过私有凭据通道将有效刷新令牌写入集成容器 `space-grants` 卷的 `/grants/managed-refresh`，属主 `10001:10001`、权限 `0600`。服务会轮换并原子更新此文件。首次令牌注入和授权失效后的重新授权均由部署方办理。
5. **核验。** 用负责人账号进入「项目资料」，新建目录、上传一份非业务测试文件并下载原件。再分别以交件和只读成员登录，核对其可见目录和上传权限。若返回 503，检查服务账号、授权和空间 / 目录 ID 是否一致。

远端 OpenCloud 接入还涉及后端容器连通性、TLS 对端信任、OIDC 回调地址和 WebDAV 请求地址。当前版本在网关、后端及客户端注册脚本中使用本机部署地址，变更部署域名时须同步调整这些配置和代码。

## 日常办理

| 板块 | 操作 |
| --- | --- |
| 工作概览、项目台账 | 概览优先显示当前成员要办理的事项。台账按业务类型、登记状态、流水号和文件名查账，从记录打开原件后可返回同一事项。工时与办理记录有独立页签。 |
| 项目资料、项目跟进 | 按文件夹交件和查找原件；从阅卷备注建立待办，指定期限、移交经办人并登记复核。单份文件上传上限为 100 MiB。 |
| 产品投向 | 从合同、补件和流水中识别产品、主体及其关系，查看引用原件。缺口可转成待办。 |
| 资产处置、资产估值 | 按标的跟踪处置进度、下一事项与期限。账面、评估、挂牌和成交价分列，比较两期前核查原件中的标的范围和计价口径。 |
| 资金穿透 | 从项目收付查到单笔及其凭证。可切换至产品或银行账户口径，核对交易双方、流水号和币种，同笔多份凭证共用一笔登记。 |
| 债权申报、事件监控 | 登记申报金额和待核事项，关联递交凭证、事件期限及办理人。 |
| 法律行动、初步法律判断、审查与复核 | 跟踪下一程序和对应文书。律师填写争点、正反依据和意见后，可将当前版本送审。复核人核看送审内容并记录结论或退补要求。 |
| 管理后台 | 开通或停用账号，维护项目成员权限，查看操作审计。 |

内部交件默认仅办理团队可见，委托人交件默认仅提交人和办理团队可见。项目负责人可以按文件调整披露范围。阅卷与调查引用保存文件 ID 和版本；同一条银行流水可保留多份出处。

在「项目资料」进入一个文件夹后，项目负责人可以批量提取该目录及子目录的业务事项，也可以为后续上传和更新开启自动提取。两项操作分别授权，处理进度和失败文件在资料页查看。律师在「项目台账」核对候选、核读原件、确认产品归属，采纳后计入正式记录。

本地资产识别可独立运行。如需补充资产线索，可在「处理记录 → 资产调查读取」一次授权目录内的当前版本，单份撤回。公开检索另行授权。管理后台「服务配置」显示服务商、模型和密钥配置状态。部署时将密钥写入本机 `.local/openai_key`，模型可通过 `.local/model.env` 的 `OPENAI_MODEL` 设置。修改宿主配置或替换密钥后重新创建 `integration` 容器。

使用 DeepSeek 时，将后台凭据保存为 `.local/deepseek_key`（仅文件所有者可读写）。可选的 Compose 配置使用 `deepseek-flash`，直接连接 DeepSeek 官方接口。切换服务商后，请在「项目资料 → 处理记录」为要处理的资料版本重新授权。

```sh
docker compose -f compose.yaml -f compose.deepseek.yaml up -d --build --no-deps integration
```

## 源码与验证

- `workbench/` 保存 Next.js 依赖、锁文件、布局与前端测试，`overlay/` 保存工作台页面、样式和图表。前端构建使用仓库根目录作为 Docker 上下文。
- `integration/` 保存 Python API、OpenCloud 访问层、SQLite 迁移、文件处理和测试。服务镜像内安装了 Poppler、Tesseract 及中英文识别数据。
- `platform-data` 保存业务库，`cloud-config` 与 `cloud-data` 保存云盘配置及原件，`space-grants` 保存可轮换的离线授权。备份及恢复步骤见[备份与恢复](./备份与恢复.md)。

```sh
docker compose config --quiet
docker compose build integration
python3 -B -m unittest discover -s integration -v
node --test workbench/tests/*.test.mjs
```

宿主机运行前端测试使用 Node.js 24。要在宿主机执行 PDF 全套测试，需要让 Poppler 的 `pdftotext`、`pdfinfo`、`pdftoppm` 位于 PATH。

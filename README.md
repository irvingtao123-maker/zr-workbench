# 中融工作台

供项目负责人、律师、经办人和委托人协作办理项目。成员在工作台交件、阅卷和跟进事项。OpenCloud 保存原件，项目权限、办理记录、证据关联和复核结果存入 SQLite。

## 本地启动

需要 Docker Engine、支持可选 `env_file` 的 Compose v2、Python 3 和支持 `-addext` 的 OpenSSL。在仓库根目录执行：

```sh
python3 -B start-cloud.py
docker compose ps
```

脚本初始化 OpenCloud、注册工作台的 OIDC 客户端、生成本地证书，并启动网关、Web、API 和云盘四个服务。初始管理员密码保存在本机 `.local/accounts.json`，启动过程根据 OpenCloud 管理员的身份 ID 配置工作台首位管理员。在浏览器中使用前，核对并信任本次安装生成的 `.local/tls/localhost-leaf.crt`。默认端口仅对本机开放。[打开工作台](https://localhost:19200/workbench/) · [打开管理后台](https://localhost:19200/workbench/admin)

管理员登录后可创建项目，在「账号与授权」为登录过的成员分配角色，再到「项目与成员」指定读写、只读或交件权限。新建实例如需使用「项目资料」，还要完成下述空间授权。暂停及再次启动同一实例使用 `docker compose stop`、`docker compose start`。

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
| 工作概览、项目台账 | 查看近期事项、里程碑、办理记录及内部工时。 |
| 项目资料、项目跟进 | 按文件夹交件和查找原件；从阅卷备注建立待办，指定期限、移交经办人并登记复核。单份文件上传上限为 100 MiB。 |
| 产品投向 | 从合同、补件和流水中识别产品、主体及其关系，查看引用原件。缺口可转成待办。 |
| 资产处置、资产估值 | 按标的核对估值基准日、挂牌、成交及回款。 |
| 资金穿透 | 核实实际收付、交易双方和出处后，按币种生成资金流向图。 |
| 债权申报、事件监控 | 登记申报金额和待核事项，关联递交凭证、事件期限及办理人。 |
| 法律行动、初步法律判断、审查与复核 | 记录行动、法律意见、引证及退改意见。 |
| 管理后台 | 开通或停用账号，维护项目成员权限，查看操作审计。 |

内部交件默认仅办理团队可见，委托人交件默认仅提交人和办理团队可见。项目负责人可以按文件调整披露范围。阅卷与调查引用保存文件 ID 和版本；同一条银行流水可保留多份出处。

本地文件识别可以独立运行。负责人可另行授权按指定公开名称检索公告，以及按原件版本、用途和模型授权发送资料。启用模型时，由部署方将密钥写入本机 `.local/openai_key`，模型名可在 `.local/model.env` 中设置为 `OPENAI_MODEL`。修改宿主配置或替换密钥后重新创建 `integration` 容器。

## 源码与验证

- `workbench/` 保存 Next.js 依赖、锁文件、布局与前端测试，`overlay/` 保存工作台页面、样式和图表。前端构建使用仓库根目录作为 Docker 上下文。
- `integration/` 保存 Python API、OpenCloud 访问层、SQLite 迁移、文件处理和测试。服务镜像内安装了 Poppler、Tesseract 及中英文识别数据。
- `platform-data` 保存业务库，`cloud-config` 与 `cloud-data` 保存云盘配置及原件，`space-grants` 保存可轮换的离线授权。备份及恢复步骤见[备份与恢复](./备份与恢复.md)。

```sh
docker compose config --quiet
docker compose build workbench integration
python3 -B -m unittest discover -s integration -v
node --test workbench/tests/*.test.mjs
```

宿主机运行前端测试使用 Node.js 24。要在宿主机执行 PDF 全套测试，需要让 Poppler 的 `pdftotext`、`pdfinfo`、`pdftoppm` 位于 PATH。

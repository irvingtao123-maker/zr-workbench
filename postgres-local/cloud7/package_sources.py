"""One explicit file boundary for previews and release overlays. No project directories."""
import hashlib
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]
UI = ('entry.css','entry.js','desk.html', 'desk.js', 'cloud.js', 'desk.css', 'flow.js', 'practice.js')
GENERATED = ('desk.js','cloud.js')
FRONTEND = tuple('frontend/src/'+name for name in """
archive-plan.ts archive.ts cloud/00-queue.js cloud/01-detail.js cloud/02-actions.js
desk/00-session.js desk/00a-idle.js desk/00b-home.js desk/01-navigation.js desk/02-milestones.js desk/03-claims-ledger.js
desk/04-follow.js desk/05-lists-reviews.js desk/06-actions.js desk/07-archives.js
desk/08-verification.js desk/09-trace.js desk/10-cloud.js desk/11-amounts.js
desk/12-entry-filing.js desk/13-origins.js desk/14-live.js""".split())
TOOLS = tuple('cloud7/'+name for name in """
build.py identity.py login-theme.conf local-preview.py package_sources.py reproduce.py grants.sql reviewer.sql web.py
model.py runner.py minute_client.py smoke.py parity.py replay.py
ops.sh pool.sh activate.sh release.sh stage.sh revert.sh model.sh""".split())
NODE_TESTS = tuple('frontend/test/'+name+'.test.mjs' for name in
                   ('plan','archive-delivery','follow-work','trace-pick','review-routing','record-correction','trace-lifecycle','navigation',
                    'govern-demand','board-demand','trace-demand','idle','home-warm'))
BUILD = ('frontend/build.mjs', 'frontend/package.json', 'frontend/package-lock.json',
         'frontend/tsconfig.json')
# Files in COMMON must survive the release build byte for byte. Business logic has no overlay.
COMMON = tuple(name+'.py' for name in """
claims claim_docs govern phase7 project_access project_build origins origin_inputs origin_register transfer_forms fee_evidence center_parse
origin_lifecycle desk_refresh meeting_flow trace_api trace_data trace_scope investigation
depth_worker practice form_export live_evidence desk_queue bulk probe8 public_cn regional8
asset_depth liquidation8""".split())
# Only these files in an existing installation are upgraded by local-preview. Other preinstalled
# sources used by the overlay are compared read-only to avoid silently clobbering customizations.
READ_ONLY = {'live_evidence.py','desk_queue.py','bulk.py','probe8.py','public_cn.py','regional8.py',
             'asset_depth.py','liquidation8.py','case_jobs.py','center_worker.py','local_project.py'}
LOCAL = ('schema_release.py','release_manifest.py','team_write.sql','team_visibility.sql','team_reader_scope.sql','team_roles.sql','team_admin.sql','team_labels.sql','team_handlers.sql','team_owner.sql','cloud_archive.py','cloud_source.py','cloud_api.py','delivery_sink.py','retention.py','local_recovery.py','team_access.sql','team_bind.py','cloud_reader.py','project_runner.py','ops_watch.py','disaster.py','disaster_db.py')
ADAPTERS = {
    'hub_sync.py': '云端身份与网关',
    'team_directory.py': '云端身份与网关',
    'team_accounts.py': '云端身份与网关',
    'cloud_oidc.py': '云端身份与网关',
    'case_store.py': '隔离验收库名',
    'case_jobs.py': '图像缓存和独立提取账号',
    'center_worker.py': '图像缓存',
    'local_project.py': '服务器使用预置空库',
    'upload_tasks.py': '提取权限和系统账号由授权清单预置',
    'minutes_ai.py': '模型调用走独立套接字',
    'desk_http.py': '入口主机和 HTTPS 来源',
    'service.py': '入口主机、监听和进程启动',
    'unified.py': '项目目录和新建项目通道',
    'public_pages.py': '公开原文挂载目录',
}


def frontend_sources():
    files = {str(p.relative_to(ROOT)) for p in (ROOT/'frontend/src').rglob('*')
             if p.is_file() or p.is_symlink()}
    if {x for x in files if not x.endswith('/.DS_Store')} != set(FRONTEND):
        raise ValueError('前端目录与源码白名单不一致，请核对缺失、新增或链接文件')
    return sorted(FRONTEND)


def checked_text(name):
    """Do not print matching lines. A build input must be code, never a private fixture."""
    path = ROOT/name
    if path.resolve()!=path or not path.is_file() or path.stat().st_nlink!=1:
        raise ValueError('源码文件类型不符 '+name)
    text = path.read_text(encoding='utf-8')
    if re.search(r'(?i)(?<![0-9a-f])[0-9a-f]{64}(?![0-9a-f])|-----BEGIN [A-Z ]*PRIVATE KEY-----'
                 r'|\bsk-[a-z0-9_-]{20,}|/Users/[a-z0-9_.-]+/|://[^/\s:@]+:[^/\s@]+@',text):
        raise ValueError('发现疑似敏感值或文件指纹，已停止打包 '+name)
    return text


def digest(root, name):
    path = root/name
    if path.resolve()!=path or not path.is_file():
        raise ValueError('缺失文件或路径包含链接 '+name)
    return hashlib.sha256(path.read_bytes()).hexdigest()


def shared_hash(root):
    files = sorted(COMMON+UI+BUILD+tuple(frontend_sources()))
    return hashlib.sha256(''.join(name+' '+digest(root,name)+'\n' for name in files).encode()).hexdigest()

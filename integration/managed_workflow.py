"""Route a platform-managed project's evidence and background work through its scoped connector."""
import os
import time

import business
import managed_space
import material_intake
import space_sync


def project_cloud(db, project_id, personal_cloud):
    binding = db.execute("SELECT spaceId, rootId FROM sync_bindings WHERE projectId=? AND id LIKE 'managed-%'",
                         (project_id,)).fetchone()
    if not binding and project_id != managed_space.configured_project():
        return personal_cloud
    if not binding or project_id != managed_space.configured_project() or binding[0] != managed_space.configured_space():
        raise business.BusinessError(503, "项目资料空间配置不一致，请联系管理员")
    cloud = managed_space.service_cloud()
    if cloud.root_id != binding[1]:
        raise business.BusinessError(503, "项目资料根目录已变更，请联系管理员")
    if material_intake.protected(db,project_id):
        cloud.approved=material_intake.approved(db,project_id)
    return cloud


def is_training(project_id, space_id):
    return (os.environ.get("WORKBENCH_MANAGED_TRAINING") == "1" and bool(project_id and space_id)
            and project_id == managed_space.configured_project() and space_id == managed_space.configured_space())


def tick_due(db, prepare, commit):
    from server import ApiError
    if os.environ.get("WORKBENCH_MANAGED_AUTO_ANALYZE", "1") != "1":
        return False
    now = time.time()
    rows = db.execute("""SELECT b.*, u.username, u.name AS ownerName FROM sync_bindings b
                         JOIN biz_users u ON b.ownerId=u.id WHERE b.id LIKE 'managed-%'
                         AND b.enabled=1 AND b.nextAt<=? AND b.leaseUntil<=?""", (now, now)).fetchall()
    progressed=False
    for row in rows:
        if material_intake.protected(db,row["projectId"]):
            # 通用 DAV 同步不带复审凭据。受保护项目只从签发入口写入并建立版本索引。
            continue
        progressed=True
        try:
            cloud = project_cloud(db, row["projectId"], None)
            actor = {"id": row["ownerId"], "name": row["ownerName"], "username": row["username"]}
            space_sync.tick(db, cloud, actor, row["id"], prepare, commit)
        except (ApiError, business.BusinessError, OSError):
            with db:
                db.execute("""UPDATE sync_bindings SET state='error',error='工作台云盘连接暂不可用',nextAt=?
                              WHERE id=? AND leaseUntil<=?""", (now + space_sync.RESCAN, row["id"], now))
    return progressed

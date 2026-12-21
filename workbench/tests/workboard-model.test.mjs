import assert from "node:assert/strict";
import test from "node:test";
import {rankTasks, offsetDay, offsetMonth, validDay, sourceHref, taskHref} from "../../overlay/workboard-model.ts";

test("one actionable row per project task even when it carries several references",()=>{
  const make=(project,id,dueDate="")=>({project,task:{id,dueDate}});
  const rows=[make("p","undated"),make("p","next","2027-01-03"),make("q","late","2026-12-01"),
    make("p","today","2026-12-31"),make("p","late","2026-12-01"),make("p","late","2026-12-01")];
  assert.deepEqual(rankTasks(rows).map(r=>r.project+"/"+r.task.id),
    ["p/late","q/late","p/today","p/next","p/undated"]);
});

test("dates remain on the local calendar across a year, leap day or short month",()=>{
  assert.equal(offsetDay("2026-12-01",-7),"2026-11-24");
  assert.equal(offsetDay("2026-12-01",7),"2026-12-08");
  assert.equal(offsetMonth("2026-12-31",1),"2027-01-01");
  assert.equal(offsetMonth("2027-01-31",-1),"2026-12-01");
  assert.ok(validDay("2028-02-29"));
  assert.equal(validDay("2026-02-29"),false);
  assert.equal(validDay("2026-11-31"),false);
  assert.equal(validDay("not-a-day"),false);
});

test("task and document actions retain the intended project and exact reference",()=>{
  const url=href=>new URL(href,"https://example.invalid");
  const target=url(sourceHref("p/2",{fileId:"a&b",etag:"v/2",location:"表 1，A3"}));
  assert.deepEqual(Object.fromEntries(target.searchParams),{view:"project-files",project:"p/2",file:"a&b",etag:"v/2",location:"表 1，A3"});
  assert.equal(url(taskHref("p/2","t&2")).searchParams.get("task"),"t&2");
});

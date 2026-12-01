import test from "node:test";
import assert from "node:assert/strict";
import { recordSourceHref, recordReturnHref, resolveProject } from "../../overlay/project-context.ts";

const trial = {id:"trial",training:true,archived:false};
const archived = {id:"archived",archived:true};
const current = {id:"current",archived:false};
const other = {id:"other",archived:false};
const projects = [trial,archived,current,other];

test("returning from an original restores only its record and ledger filters in the authorized project",()=>{
  const origin=new URL("https://example.test/workbench/?view=projects&project=work&ledgerKind=flow&ledgerQ=BR-01&unknown=omit#ledger-review");
  const source=new URL(recordSourceHref("work","item 1","file","version","第 2 页",origin),origin);
  assert.equal(source.searchParams.get("etag"),"version");
  const back=new URL(recordReturnHref("work",source.searchParams),origin);
  assert.deepEqual(Object.fromEntries(back.searchParams),{view:"projects",project:"work",entry:"item 1",ledgerKind:"flow",ledgerQ:"BR-01"});
  assert.equal(back.hash,"#ledger-review");
  source.searchParams.set("backView","https://other.test");
  assert.equal(recordReturnHref("work",source.searchParams),"");
});

test("the normal entry opens an active official project before archived or training projects",()=>{
  assert.equal(resolveProject(projects,""),current);
  assert.equal(resolveProject([trial,archived],""),archived);
  assert.equal(resolveProject([trial],""),undefined);
  assert.equal(resolveProject([],""),undefined);
});

test("explicit project links keep their context and an inaccessible link cannot select a different project",()=>{
  for(const project of projects)assert.equal(resolveProject(projects,project.id),project);
  assert.equal(resolveProject(projects,"removed"),undefined);
});

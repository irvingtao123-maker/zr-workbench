import test from "node:test";
import assert from "node:assert/strict";
import { resolveProject } from "../../overlay/project-context.ts";

const trial = {id:"trial",training:true,archived:false};
const archived = {id:"archived",archived:true};
const current = {id:"current",archived:false};
const other = {id:"other",archived:false};
const projects = [trial,archived,current,other];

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

import test from "node:test";
import assert from "node:assert/strict";
import { cents, groupEdges, registerFlows, yuan } from "../../overlay/asset-register.ts";

const base = {
  id:"a", type:"flow", projectId:"p", title:"工程款", status:"实付", date:"2026-03-16", fromParty:"甲",
  toParty:"乙", amount:"100.02", cashDirection:"expense", transferRef:"01", source:"回单", notes:"", auctionAmount:"",
};

test("one transaction can have several sources; aggregation retains cents and excludes draft and ambiguous records", () => {
  const rows = [
    {...base, amount:"999999999999999999.99"}, {...base, amount:"999999999999999999.99"},
    {...base, id:"b", transferRef:"02", amount:"0.01"},
    {...base, id:"c", transferRef:"03", status:"实收", cashDirection:"income"},
    {...base, id:"d", transferRef:"", status:"待核对"},
    {...base, id:"e", transferRef:""}, {...base, id:"f", transferRef:""},
    {...base, id:"g", transferRef:"04", aiDraft:true}, {...base, id:"h", transferRef:"05", cashDirection:"income"},
  ];
  const {movements,pending} = registerFlows(rows);
  assert.equal(movements.length,3);
  assert.deepEqual(pending.map(p=>p.id), ["d","e","f","h"]);
  assert.equal(yuan(groupEdges(movements,"expense")[0].amount),"1,000,000,000,000,000,000");
  assert.equal(groupEdges(movements,"income")[0].amount,10002n);
  assert.equal(cents(""),null);
  assert.equal(cents("-10"),null);
});

test("matching counterparties across transaction legs do not establish a downstream product holding", () => {
  const {movements} = registerFlows([base, {...base,id:"b",transferRef:"02",fromParty:"乙",toParty:"丙"}]);
  assert.equal(movements[0].to.label,movements[1].from.label);
  assert.notEqual(movements[0].to.id,movements[1].from.id);
});

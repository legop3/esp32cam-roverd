import test from "node:test";
import assert from "node:assert/strict";
import {resetConstructors} from "../serial-reset.mjs";
test("combined boot reset matches Unix esptool, fallback uses separate signals",async()=>{
  const calls=[];
  const port={async setSignals(s){calls.push(s)}};
  const r=resetConstructors(port,()=>{},async ms=>calls.push(ms));
  await r.classicReset(null,50).reset();
  assert.deepEqual(calls,[{dataTerminalReady:false,requestToSend:false},{dataTerminalReady:true,requestToSend:true},{dataTerminalReady:false,requestToSend:true},100,{dataTerminalReady:true,requestToSend:false},50,{dataTerminalReady:false,requestToSend:false},{dataTerminalReady:false}]);
  calls.length=0;await r.classicReset(null,550).reset();assert.ok(calls.includes(550));
  calls.length=0;await r.classicReset(null,50).reset();assert.deepEqual(calls,[{dataTerminalReady:false},{requestToSend:true},100,{dataTerminalReady:true},{requestToSend:false},50,{dataTerminalReady:false}]);
});
test("hard reset actually asserts and releases RTS",async()=>{
  const calls=[];const r=resetConstructors({async setSignals(s){calls.push(s)}},()=>{},async ms=>calls.push(ms));
  await r.hardReset().reset();
  assert.deepEqual(calls,[{dataTerminalReady:false,requestToSend:true},100,{dataTerminalReady:false,requestToSend:false}]);
});

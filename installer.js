import {ESPLoader,Transport} from "esptool-js";
const $=id=>document.getElementById(id);
let pending=null;
const log=s=>{$("installLog").textContent+=String(s)+"\n";$("installLog").scrollTop=$("installLog").scrollHeight};
async function api(path,data){const res=await fetch(path,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(data)});if(!res.ok)throw Error(await res.text());return res.json()}
function binary(bytes){let result="";for(let i=0;i<bytes.length;i+=8192)result+=String.fromCharCode(...bytes.subarray(i,i+8192));return result}
async function enroll(){
  if(!pending)return;
  
  await api("/enroll-flash",{token:pending.token,hostname:pending.hostname});
  $("installStage").textContent="Firmware flashed and container configuration saved. Reset the ESP32 if necessary and wait for the hardware connection.";
  $("wifiPassword").value="";pending=null;$("enrollRetry").hidden=true;window.dispatchEvent(new Event("roverd-enrolled"));
}
$("enrollRetry").onclick=async()=>{try{await enroll()}catch(e){log(e.message)}};
$("flashSetup").onclick=async()=>{
  if(!$("wifiSSID").value){$("installStage").textContent="Enter Wi-Fi network name";return}
  const button=$("flashSetup");button.disabled=true;$("downloadFlash").disabled=true;$("installLog").textContent="";let transport=null;
  try{
    // User gesture must precede asynchronous firmware preparation.
    const port=await navigator.serial.requestPort();
    $("installStage").textContent="Preparing personalized firmware…";
    const prepared=await api("/prepare-flash",{ssid:$("wifiSSID").value,password:$("wifiPassword").value,server:$("containerAddress").value.trim(),port:Number($("containerPort").value)});
    const entries=[["bootloader.bin",0x1000],["partitions.bin",0x8000],["boot_app0.bin",0xe000],["firmware.bin",0x10000]];
    const fileArray=await Promise.all(entries.map(async([name,address])=>{const res=await fetch("/firmware/"+name);if(!res.ok)throw Error("Missing firmware: "+name);return {address,data:binary(new Uint8Array(await res.arrayBuffer()))}}));
    fileArray.push({address:0x310000,data:atob(prepared.config)});
    transport=new Transport(port,true);
    const loader=new ESPLoader({transport,baudrate:115200,terminal:{clean(){},writeLine:log,write:log}});
    $("installStage").textContent="Connecting to bootloader…";
    await loader.main();
    if(loader.chip.CHIP_NAME!=="ESP32")throw Error("Only classic ESP32-CAM is supported");
    await loader.writeFlash({fileArray,flashSize:"keep",flashMode:"keep",flashFreq:"keep",eraseAll:false,compress:true,reportProgress:(i,w,t)=>{$("installStage").textContent="Flashing part "+(i+1)+"/"+fileArray.length+" · "+Math.round(w/t*100)+"%"}});
    await loader.after("hard_reset");
    pending={token:prepared.token,hostname:prepared.hostname};$("enrollRetry").hidden=false;
    await enroll();
  }catch(e){$("installStage").textContent="Error: "+e.message;log(e.message)}
  finally{if(transport)await transport.disconnect().catch(()=>{});button.disabled=false;$("downloadFlash").disabled=false}
};
$("downloadFlash").onclick=async()=>{
  if(!$("wifiSSID").value){$("installStage").textContent="Enter Wi-Fi network name";return}
  if(!confirm("Generate a personalized image and replace the saved board pairing? The old board will stop connecting until reflashed."))return;
  $("downloadFlash").disabled=true;$("flashSetup").disabled=true;
  try{
    $("installStage").textContent="Preparing personalized firmware…";
    const res=await fetch("/download-flash",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({ssid:$("wifiSSID").value,password:$("wifiPassword").value,server:$("containerAddress").value.trim(),port:Number($("containerPort").value)})});
    if(!res.ok)throw Error(await res.text());
    const blob=await res.blob(),url=URL.createObjectURL(blob),a=document.createElement("a");
    a.href=url;a.download="esp32cam-roverd.bin";document.body.append(a);a.click();a.remove();setTimeout(()=>URL.revokeObjectURL(url),60000);
    $("cliFlash").hidden=false;$("installStage").textContent="Firmware ready; pairing saved. Flash the downloaded file with esptool, then reset the ESP32.";
    $("wifiPassword").value="";pending=null;$("enrollRetry").hidden=true;window.dispatchEvent(new Event("roverd-enrolled"));
  }catch(e){$("installStage").textContent="Error: "+e.message;log(e.message)}
  finally{$("downloadFlash").disabled=false;$("flashSetup").disabled=false}
};

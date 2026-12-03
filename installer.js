import {ESPLoader,Transport} from "esptool-js";
import {resetConstructors} from "./serial-reset.mjs";
const $=id=>document.getElementById(id);
let pending=null;
const log=s=>{$("installLog").textContent+=String(s)+"\n";$("installLog").scrollTop=$("installLog").scrollHeight};
async function api(path,data){const res=await fetch(path,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(data)});if(!res.ok)throw Error(await res.text());return res.json()}
function binary(bytes){let result="";for(let i=0;i<bytes.length;i+=8192)result+=String.fromCharCode(...bytes.subarray(i,i+8192));return result}
async function enroll(){
  if(!pending)return;
  
  await api("/enroll-flash",{token:pending.token,hostname:pending.hostname});
  $("installStage").textContent="Firmware flashed and container configuration saved. Reset the ESP32 if necessary and wait for the hardware connection.";
  pending=null;$("enrollRetry").hidden=true;window.dispatchEvent(new Event("roverd-enrolled"));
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
    const res=await fetch("/firmware/merged.bin");
    if(!res.ok)throw Error("Missing merged firmware");
    const image=new Uint8Array(await res.arrayBuffer());
    if(image.length>0x310000)throw Error("Firmware overlaps configuration partition");
    const block=atob(prepared.config);
    if(block.length!==4096)throw Error("Invalid configuration partition");
    const full=new Uint8Array(0x311000).fill(255);
    full.set(image);
    full.set(Uint8Array.from(block,c=>c.charCodeAt(0)),0x310000);
    const fileArray=[{address:0,data:binary(full)}];
    transport=new Transport(port,false);
    const loader=new ESPLoader({transport,baudrate:115200,romBaudrate:115200,serialOptions:{dataBits:8,stopBits:1,parity:"none",flowControl:"none",bufferSize:65536},resetConstructors:resetConstructors(port,log),terminal:{clean(){},writeLine:log,write:log}});
    $("installStage").textContent="Connecting to bootloader…";
    await loader.main($("manualBoot").checked?"no_reset":"default_reset");
    if(loader.chip.CHIP_NAME!=="ESP32")throw Error("Only classic ESP32-CAM is supported");
    await loader.writeFlash({fileArray,flashSize:"keep",flashMode:"keep",flashFreq:"keep",eraseAll:false,compress:true,reportProgress:(i,w,t)=>{$("installStage").textContent="Flashing part "+(i+1)+"/"+fileArray.length+" · "+Math.round(w/t*100)+"%"}});
    pending={token:prepared.token,hostname:prepared.hostname};$("enrollRetry").hidden=false;
    await enroll();
    await loader.after("hard_reset");
    $("installStage").textContent="Firmware flashed, paired and reset. Waiting for ESP32 connection.";
  }catch(e){$("installStage").textContent="Error: "+e.message;log(e.message);if(e.message.includes("Failed to connect"))log("Automatic connection failed. Hold IO0, tap RST, release IO0, enable Manual bootloader mode and retry.")}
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
    pending=null;$("enrollRetry").hidden=true;window.dispatchEvent(new Event("roverd-enrolled"));
  }catch(e){$("installStage").textContent="Error: "+e.message;log(e.message)}
  finally{$("downloadFlash").disabled=false;$("flashSetup").disabled=false}
};

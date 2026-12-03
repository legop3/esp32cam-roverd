// Match esptool's UnixTightReset and HardReset using Web Serial signals.
export function resetConstructors(port,log=()=>{},sleep=ms=>new Promise(resolve=>setTimeout(resolve,ms))){
  let attempt=0;
  const signals=(dtr,rts)=>port.setSignals({dataTerminalReady:dtr,requestToSend:rts});
  return {
    classicReset:(_transport,delay)=>({async reset(){
      const n=attempt++;
      const hold=delay===50?50:550;
      log("Reset attempt "+(n+1)+": "+(n%3===2?"classic sequential":"combined DTR/RTS")+"; boot hold "+hold+" ms");
      if(n%3===2){
        await port.setSignals({dataTerminalReady:false});
        await port.setSignals({requestToSend:true});
        await sleep(100);
        await port.setSignals({dataTerminalReady:true});
        await port.setSignals({requestToSend:false});
        await sleep(hold);
        await port.setSignals({dataTerminalReady:false});
      }else{
        await signals(false,false);
        await signals(true,true);
        await signals(false,true);
        await sleep(100);
        await signals(true,false);
        await sleep(hold);
        await signals(false,false);
        await port.setSignals({dataTerminalReady:false});
      }
    }}),
    hardReset:()=>({async reset(){
      await signals(false,true);
      await sleep(100);
      await signals(false,false);
    }})
  };
}

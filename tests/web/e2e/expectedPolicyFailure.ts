type RequestIdentity={url():string;method():string};

export function expectedPolicyFailure(original:RequestIdentity){
  let responseSeen=false,consoleSeen=false;
  return {
    response:(request:RequestIdentity,status:number)=>{
      if(responseSeen||request!==original||original.method()!=='POST'||status!==408)return false;
      responseSeen=true;return true;
    },
    console:(url:string,message:string)=>{
      if(!responseSeen||consoleSeen||url!==original.url()||
        !/^Failed to load resource: the server responded with a status of 408 \([^)]+\)$/.test(message))return false;
      consoleSeen=true;return true;
    },
  };
}

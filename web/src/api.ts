export type Json = any;
export class ApiError extends Error { constructor(public status:number, message:string, public body?:unknown){super(message);} }
export class ApiClient {
  constructor(public base:string, public accountKey:string, public adminKey:string, public accessToken:string="") {}
  async request<T=Json>(path:string, options:RequestInit={}, role:"user"|"admin"|"public"="user"):Promise<T>{
    const headers=new Headers(options.headers); headers.set("Accept","application/json");
    if(options.body) headers.set("Content-Type","application/json");
    if(this.accessToken) headers.set("Authorization","Bearer "+this.accessToken);
    else if(role==="user" && this.accountKey) headers.set("X-API-Key",this.accountKey);
    else if(role==="admin" && this.adminKey) headers.set("X-Admin-Key",this.adminKey);
    let response:Response;
    try { response=await fetch(this.base.replace(/\/$/,"")+path,{...options,headers}); }
    catch(e){throw new ApiError(0,e instanceof Error?e.message:"Network/CORS error");}
    if(response.status===204) return undefined as T;
    const raw=await response.text(); let data:any=raw;
    try{data=raw?JSON.parse(raw):null;}catch{}
    if(!response.ok) throw new ApiError(response.status, data?.detail??response.statusText,data);
    return data as T;
  }
  get<T=Json>(path:string,role:"user"|"admin"|"public"="user"){return this.request<T>(path,{},role);}
  post<T=Json>(path:string,body?:unknown,role:"user"|"admin"|"public"="user",idempotency?:string){const h:Record<string,string>={};if(idempotency)h["Idempotency-Key"]=idempotency;return this.request<T>(path,{method:"POST",headers:h,body:body===undefined?undefined:JSON.stringify(body)},role);}
  patch<T=Json>(path:string,body:unknown,role:"user"|"admin"="user"){return this.request<T>(path,{method:"PATCH",body:JSON.stringify(body)},role);}
  delete<T=Json>(path:string,role:"user"|"admin"="user"){return this.request<T>(path,{method:"DELETE"},role);}
  async websocketUrl(after=0):Promise<string>{
    const result=await this.post<{ticket:string}>("/ws/ticket");
    const u=new URL(this.base||window.location.origin); u.protocol=u.protocol==="https:"?"wss:":"ws:"; u.pathname=u.pathname.replace(/\/$/,"")+"/ws/events";u.searchParams.set("ticket",result.ticket);u.searchParams.set("after",String(after));return u.toString();
  }
}
export const money=(v:unknown)=>v==null?"—":Number(v).toLocaleString(undefined,{maximumFractionDigits:2});

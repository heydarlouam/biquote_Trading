import {useEffect,useMemo,useRef,useState} from "react";
import {Activity,ArrowDownLeft,ArrowUpRight,BarChart3,Bell,BookOpen,BriefcaseBusiness,CheckCircle2,ChevronRight,CircleDollarSign,Clock3,Code2,Database,Eye,EyeOff,Gauge,History,KeyRound,LayoutDashboard,LogOut,Play,Plus,RefreshCw,Shield,SlidersHorizontal,Trash2,UserRound,Wallet,Wifi,WifiOff,XCircle} from "lucide-react";
import {ApiClient,ApiError,money} from "./api";
import * as signalR from "@microsoft/signalr";
import {createChart,CandlestickSeries,CrosshairMode} from "lightweight-charts";

type Tab="overview"|"profile"|"trade"|"positions"|"history"|"account"|"admin"|"deposit"|"withdrawal"|"transactions"|"tests"|"api";
const configuredApiBase=(import.meta as ImportMeta & {env?:{VITE_API_BASE_URL?:string;DEV?:boolean}}).env?.VITE_API_BASE_URL;
const apiBaseDefault=configuredApiBase===undefined?((import.meta as ImportMeta & {env?:{DEV?:boolean}}).env?.DEV?"http://127.0.0.1:8000":window.location.origin):configuredApiBase;
const fmt=(v:any)=>v==null?"—":String(v);
type AuthSession={accessToken:string;refreshToken:string;expiresIn:number;tokenType:"Bearer";user:{id:string;email:string;fullName:string;role:"user"|"admin";accountId:string|null}};

async function authRequest(base:string,path:string,body:any){
 const response=await fetch(base.replace(/\/$/,"")+path,{method:"POST",headers:{"Accept":"application/json","Content-Type":"application/json"},body:JSON.stringify(body)});
 const data=await response.json().catch(()=>({}));
 if(!response.ok)throw new Error(data.detail||response.statusText||"Authentication failed");
 return data;
}

export default function App(){
 const [session,setSession]=useState<AuthSession|null>(null);
 const [authReady,setAuthReady]=useState(false);
 const [authError,setAuthError]=useState("");
 const [authBusy,setAuthBusy]=useState(false);
 const [base,setBase]=useState(apiBaseDefault);
 useEffect(()=>{
  let active=true;
  const restore=async()=>{
   const raw=sessionStorage.getItem("tm_auth_session");
   if(!raw){if(active)setAuthReady(true);return;}
   try{
    const saved=JSON.parse(raw) as AuthSession;
    const check=await fetch(base.replace(/\/$/,"")+"/auth/me",{headers:{Authorization:"Bearer "+saved.accessToken}});
    if(check.ok){const data=await check.json();if(active)setSession({...saved,user:data.user});}
    else{
     const next=await authRequest(base,"/auth/refresh",{refreshToken:saved.refreshToken});
     if(active){sessionStorage.setItem("tm_auth_session",JSON.stringify(next));setSession(next);}
    }
   }catch{sessionStorage.removeItem("tm_auth_session");}
   finally{if(active)setAuthReady(true);}
  };
  void restore();return()=>{active=false;};
 },[]);
 useEffect(()=>{
  if(!session)return;
  const delay=Math.max(30000,(session.expiresIn-60)*1000);
  const timer=window.setTimeout(async()=>{
   try{const next=await authRequest(base,"/auth/refresh",{refreshToken:session.refreshToken});sessionStorage.setItem("tm_auth_session",JSON.stringify(next));setSession(next);}
   catch{sessionStorage.removeItem("tm_auth_session");setSession(null);setAuthError("Your session expired. Please sign in again.");}
  },delay);
  return()=>window.clearTimeout(timer);
 },[session,base]);
 async function submitAuth(path:string,payload:any){setAuthBusy(true);setAuthError("");try{const next=await authRequest(base,path,payload) as AuthSession;const expected=window.location.pathname.startsWith("/admin")?"admin":"user";if(next.user.role!==expected)throw new Error(expected==="admin"?"This is a user account. Sign in at the user portal.":"This is an admin account. Sign in at /admin.");sessionStorage.setItem("tm_auth_session",JSON.stringify(next));setSession(next);}catch(e){setAuthError(e instanceof Error?e.message:String(e));}finally{setAuthBusy(false);}}
 async function signOut(){if(session){try{await authRequest(base,"/auth/logout",{refreshToken:session.refreshToken});}catch{}}sessionStorage.removeItem("tm_auth_session");setSession(null);}
 if(!authReady)return <div className="auth-shell"><div className="auth-card">Restoring secure session…</div></div>;
 if(!session)return <AuthPage base={base} setBase={setBase} admin={window.location.pathname.startsWith("/admin")} busy={authBusy} error={authError} submit={submitAuth}/>;
 const expected=window.location.pathname.startsWith("/admin")?"admin":"user";
 if(session.user.role!==expected)return <div className="auth-shell"><div className="auth-card"><h1>Wrong portal</h1><p>This account belongs to the {session.user.role} portal.</p><a className="auth-link" href={session.user.role==="admin"?"/admin":"/"}>Open {session.user.role} portal</a><button className="secondary" onClick={signOut}>Sign out</button></div></div>;
 return <TradingWorkspace initialBase={base} accessToken={session.accessToken} role={session.user.role} user={session.user} onLogout={signOut}/>;
}

function AuthPage({base,setBase,admin,busy,error,submit}:{base:string;setBase:(v:string)=>void;admin:boolean;busy:boolean;error:string;submit:(path:string,payload:any)=>Promise<void>}){
 const [mode,setMode]=useState<"login"|"register">("login");
 const [fullName,setFullName]=useState("");const [email,setEmail]=useState("");const [password,setPassword]=useState("");const [adminKey,setAdminKey]=useState("");
 return <div className="auth-shell"><div className="auth-brand"><div className="brandmark">B</div><div><b>BIQUOTE</b><small>TRADING PLATFORM</small></div></div><section className="auth-card"><div className="auth-heading"><span className="eyebrow">{admin?"ADMIN PORTAL":"CLIENT PORTAL"}</span><h1>{mode==="login"?"Welcome back":admin?"Create administrator account":"Create your account"}</h1><p>{admin?"Administrative access is separated from customer trading accounts.":"Sign in to your demo trading workspace."}</p></div><div className="auth-tabs"><button className={mode==="login"?"active":""} onClick={()=>setMode("login")}>Sign in</button><button className={mode==="register"?"active":""} onClick={()=>setMode("register")}>Register</button></div>{mode==="register"&&<label>Full name<input autoComplete="name" value={fullName} onChange={e=>setFullName(e.target.value)} placeholder="Your full name"/></label>}<label>Email<input type="email" autoComplete="email" value={email} onChange={e=>setEmail(e.target.value)} placeholder="name@example.com"/></label><label>Password<input type="password" autoComplete={mode==="login"?"current-password":"new-password"} value={password} onChange={e=>setPassword(e.target.value)} placeholder="At least 10 characters"/></label>{admin&&mode==="register"&&<label>Admin registration key<input type="password" autoComplete="off" value={adminKey} onChange={e=>setAdminKey(e.target.value)} placeholder="TRADING_ADMIN_KEY"/></label>}{error&&<div className="alert error">{error}</div>}<button className="primary auth-submit" disabled={busy||!email||!password||(mode==="register"&&(!fullName.trim()||(admin&&!adminKey)))} onClick={()=>void submit(mode==="login"?"/auth/login":admin?"/auth/admin/register":"/auth/register",mode==="login"?{email,password}:admin?{fullName,email,password,adminKey}:{fullName,email,password})}>{busy?"Please wait…":mode==="login"?"Sign in":"Create account"}</button><p className="auth-switch">{admin?"Customer?":"Administrator?"} <a href={admin?"/":"/admin"}>Open {admin?"customer":"admin"} portal</a></p><details className="auth-config"><summary>Connection settings</summary><label>API base URL<input value={base} onChange={e=>setBase(e.target.value)} placeholder="https://trade.tmtrustmoney.com"/></label></details></section><small className="auth-footer">DEMO TRADING · SECURE ACCOUNT ACCESS</small></div>;
}

function TradingWorkspace({initialBase,accessToken,role,user,onLogout}:{initialBase:string;accessToken:string;role:"user"|"admin";user:AuthSession["user"];onLogout:()=>void}){
 const [base,setBase]=useState(initialBase),[accountKey,setAccountKey]=useState(role==="user"?accessToken:""),[adminKey,setAdminKey]=useState(role==="admin"?accessToken:"");
 const [showAccountKey,setShowAccountKey]=useState(false);
 const [savedAccount,setSavedAccount]=useState(false),[savedAdmin,setSavedAdmin]=useState(false);
 const [tab,setTab]=useState<Tab>(role==="admin"?"admin":"trade"),[busy,setBusy]=useState(false),[error,setError]=useState(""),[notice,setNotice]=useState("");
 const [account,setAccount]=useState<any>(null),[quotes,setQuotes]=useState<any[]>([]),[instruments,setInstruments]=useState<any[]>([]),[positions,setPositions]=useState<any[]>([]),[orders,setOrders]=useState<any[]>([]),[history,setHistory]=useState<any[]>([]);
 const [health,setHealth]=useState<any>(null),[ready,setReady]=useState<any>(null),[events,setEvents]=useState<any[]>([]),[wsState,setWsState]=useState("disconnected");
 const [symbol,setSymbol]=useState("BTCUSD"),[side,setSide]=useState("buy"),[type,setType]=useState("market"),[volume,setVolume]=useState("0.01"),[price,setPrice]=useState(""),[sl,setSl]=useState(""),[tp,setTp]=useState(""),[comment,setComment]=useState("");
 const [bqTick,setBqTick]=useState<any>(null),[bqSymbolInfo,setBqSymbolInfo]=useState<any>(null),[bqConnection,setBqConnection]=useState("connecting"),[timeframe,setTimeframe]=useState("5m");
 const [adminAccounts,setAdminAccounts]=useState<any[]>([]),[adminAccountId,setAdminAccountId]=useState(""),[newBalance,setNewBalance]=useState("0"),[newLeverage,setNewLeverage]=useState("300"),[newStopOut,setNewStopOut]=useState("0"),[newMarginCall,setNewMarginCall]=useState("0"),[newName,setNewName]=useState("Demo Account"),[createdKey,setCreatedKey]=useState("");
 const [revealedAccountKeys,setRevealedAccountKeys]=useState<Record<string,string>>({});
 const [balanceHistory,setBalanceHistory]=useState<any>(null),[balanceHistoryLoading,setBalanceHistoryLoading]=useState(false);
 const [wallets,setWallets]=useState<any[]>([]);
 const [transactions,setTransactions]=useState<any[]>([]);
 const [transactionTypeFilter,setTransactionTypeFilter]=useState("all");
 const [transactionStatusFilter,setTransactionStatusFilter]=useState("all");
 const [selectedWalletId,setSelectedWalletId]=useState("");
 const [fundingAmount,setFundingAmount]=useState("");
 const [withdrawalAddress,setWithdrawalAddress]=useState("");
 const [walletDraft,setWalletDraft]=useState<any>({name:"",currency:"USDT",network:"TRC20",wallet_address:"",image_url:"",is_active:true,display_order:0});
 const [editingWalletId,setEditingWalletId]=useState<string|null>(null);
 const [editor,setEditor]=useState<any>(null),[editorDraft,setEditorDraft]=useState<any>({});
 const [testResults,setTestResults]=useState<any[]>([]),[rawPath,setRawPath]=useState("/health"),[rawMethod,setRawMethod]=useState("GET"),[rawBody,setRawBody]=useState("{}"),[rawResult,setRawResult]=useState<any>(null);
 const ws=useRef<WebSocket|null>(null);
 const api=useMemo(()=>new ApiClient(base,accountKey,adminKey,accessToken),[base,accountKey,adminKey,accessToken]);
 const authed=!!accountKey,admin=!!adminKey;
 const selectedAdminAccount=adminAccounts.find((item:any)=>item.id===adminAccountId)||null;
 const selectedInstrument=instruments.find((item:any)=>item.symbol===symbol)||null;
 const minVolume=Number(selectedInstrument?.minVolume??0.01),volumeStep=Number(selectedInstrument?.volumeStep??0.01),maxVolume=Number(selectedInstrument?.maxVolume??1);
 async function action<T>(fn:()=>Promise<T>,success?:string):Promise<T|undefined>{setBusy(true);setError("");setNotice("");try{const v=await fn();if(success)setNotice(success);return v;}catch(e){setError(e instanceof ApiError?`HTTP ${e.status}: ${e.message}`:String(e));return undefined;}finally{setBusy(false);}}
 async function refresh(){if(!accountKey)return;await action(async()=>{const [a,q,i,p,o,h]=await Promise.all([api.get("/account"),api.get("/quotes"),api.get("/instruments"),api.get("/positions"),api.get("/orders"),api.get("/history?limit=100")]);setAccount(a);setQuotes(q.quotes||[]);setInstruments(i||[]);setPositions(p||[]);setOrders(o||[]);setHistory(h||[]);});}
 useEffect(()=>{
  let stopped=false;
  let subscribed=false;
  setBqTick(null);setBqSymbolInfo(null);setBqConnection("connecting");
  void fetch("https://biquote.io/api/symbols/"+encodeURIComponent(symbol)).then(r=>{if(!r.ok)throw new Error("Symbol metadata HTTP "+r.status);return r.json();}).then(v=>{if(!stopped)setBqSymbolInfo(v);}).catch(()=>{if(!stopped)setBqSymbolInfo(null);});
  void fetch("https://biquote.io/api/"+encodeURIComponent(symbol)).then(r=>{if(!r.ok)throw new Error("Quote HTTP "+r.status);return r.json();}).then(v=>{if(!stopped)setBqTick(v);}).catch(()=>{});
  const connection=new signalR.HubConnectionBuilder().withUrl("https://biquote.io/hubs/tick",{withCredentials:false}).withAutomaticReconnect().build();
  connection.on("ReceiveTick",(payload:any)=>{
   if(stopped)return;
   const ticks=Array.isArray(payload)?payload:[payload];
   const tick=ticks.find((item:any)=>String(item?.symbol).toUpperCase()===symbol.toUpperCase());
   if(tick)setBqTick(tick);
  });
  connection.onreconnected(async()=>{
   if(stopped)return;
   try{await connection.invoke("Subscribe",[symbol]);subscribed=true;if(!stopped)setBqConnection("live");}
   catch(error){console.error("Biquote resubscription failed:",error);if(!stopped)setBqConnection("reconnecting");}
  });
  // React StrictMode runs setup/cleanup during development. Do not stop a hub
  // while its initial negotiate request is still in flight.
  const startup=connection.start().then(async()=>{
   if(stopped)return;
   await connection.invoke("Subscribe",[symbol]);
   subscribed=true;
   if(!stopped)setBqConnection("live");
  }).catch(error=>{
   console.error("Biquote SignalR startup failed:",error);
   if(!stopped)setBqConnection("offline");
  });
  return()=>{
   stopped=true;
   void (async()=>{
    await startup;
    if(subscribed&&connection.state===signalR.HubConnectionState.Connected){
     try{await connection.invoke("Unsubscribe",[symbol]);}
     catch(error){console.warn("Biquote unsubscribe failed:",error);}
    }
    try{await connection.stop();}
    catch(error){console.warn("Biquote stop failed:",error);}
   })();
  };
 },[symbol]);
 useEffect(()=>{if(accountKey)refresh();},[accountKey,base,api]);
 useEffect(()=>{if(tab==="admin"&&adminKey)void loadAdmin();},[tab,adminKey,base,api]);
 useEffect(()=>{
  if(!accessToken||!["deposit","withdrawal","admin"].includes(tab))return;
  let active=true;
  api.get("/wallets",role==="admin"?"admin":"user").then((result:any)=>{if(active){setWallets(result.wallets||[]);setSelectedWalletId(current=>current||result.wallets?.[0]?.id||"");}}).catch(()=>{if(active)setWallets([]);});
  return()=>{active=false;};
 },[accessToken,base,api,role,tab]);
 useEffect(()=>{if(!accessToken||tab!=="transactions")return;void loadTransactions();},[accessToken,base,api,role,tab,transactionTypeFilter,transactionStatusFilter]);
 useEffect(()=>{let active=true;if(!adminKey||!adminAccountId){setBalanceHistory(null);return;}setBalanceHistoryLoading(true);api.get(`/accounts/${encodeURIComponent(adminAccountId)}/balance-history`,"admin").then(data=>{if(active)setBalanceHistory(data);}).catch(e=>{if(active)setBalanceHistory({error:e instanceof Error?e.message:String(e)});}).finally(()=>{if(active)setBalanceHistoryLoading(false);});return()=>{active=false;};},[adminKey,adminAccountId,base,api]);
 useEffect(()=>{if(!accountKey||!["positions","profile"].includes(tab))return;let stopped=false;const updateValuation=async()=>{try{const [a,p,o]=await Promise.all([api.get("/account"),api.get("/positions"),api.get("/orders")]);if(!stopped){setAccount(a);setPositions(p||[]);setOrders(o||[]);}}catch(error){if(!stopped)console.warn("Account profile refresh failed:",error);}};void updateValuation();const timer=window.setInterval(updateValuation,1000);return()=>{stopped=true;window.clearInterval(timer);};},[accountKey,base,tab,api]);
 useEffect(()=>{if(!accountKey){setWsState("disconnected");return;}let stopped=false;let retryTimer:number|undefined;let retryDelay=1000;let lastSequence=0;let socket:WebSocket|null=null;const connect=async()=>{try{const url=await api.websocketUrl(lastSequence);if(stopped)return;socket=new WebSocket(url);ws.current=socket;socket.onopen=()=>{retryDelay=1000;setWsState("connected");};socket.onmessage=e=>{try{const data=JSON.parse(e.data);if(typeof data.sequence==="number")lastSequence=Math.max(lastSequence,data.sequence);setEvents(old=>[data,...old].slice(0,100));if(data.type==="ReceiveAccount")setAccount(data.account);if(data.type!=="ReceiveAccount")void refresh();}catch{}};socket.onerror=()=>setWsState("error");socket.onclose=()=>{if(stopped)return;setWsState("disconnected");retryTimer=window.setTimeout(connect,retryDelay);retryDelay=Math.min(retryDelay*2,15000);};}catch{if(stopped)return;setWsState("error");retryTimer=window.setTimeout(connect,retryDelay);retryDelay=Math.min(retryDelay*2,15000);}};void connect();return()=>{stopped=true;if(retryTimer!==undefined)window.clearTimeout(retryTimer);socket?.close();if(ws.current===socket)ws.current=null;};},[accountKey,base,api]);
 async function place(){await action(async()=>{const payload={symbol,side,type,volume,...(type==="market"?{}:{price:price||null}),stopLoss:sl||null,takeProfit:tp||null,comment};await api.post("/orders",payload,"user",createRequestId());await refresh();},"Order request submitted.");}
 async function loadAdmin(){await action(async()=>{const [h,r,list]=await Promise.allSettled([api.get("/health","admin"),api.get("/ready","admin"),api.get("/accounts","admin")]);if(h.status==="fulfilled")setHealth(h.value);if(r.status==="fulfilled")setReady(r.value);else if(r.reason instanceof ApiError)setReady({status:"not_ready",httpStatus:r.reason.status,detail:(r.reason.body as any)?.detail??r.reason.message});if(list.status==="fulfilled"){setAdminAccounts(list.value.accounts||[]);if(adminAccountId&&!list.value.accounts?.some((item:any)=>item.id===adminAccountId))setAdminAccountId("");}},"Admin account list refreshed.");}
 async function createAccount(){const r=await action(async()=>{const created=await api.post("/accounts",{balance:newBalance,leverage:Number(newLeverage),stopOutLevel:newStopOut,marginCallLevel:newMarginCall,name:newName},"admin");const list=await api.get("/accounts","admin");setAdminAccounts(list.accounts||[]);return created;},"Demo account created. Save the account ID and one-time demo key.");if(r){setAdminAccountId(r.accountId);setCreatedKey(r.accountKey);}}
 async function rotateAccountKey(accountId:string){const id=accountId.trim();if(!id)return;if(!confirm("Issue a new API key for this account? The current key will stop working immediately. The new key can only be viewed now and will not be stored by the server."))return;await action(async()=>{const result=await api.post("/accounts/"+encodeURIComponent(id)+"/rotate-key",undefined,"admin");setRevealedAccountKeys(current=>({...current,[id]:result.accountKey}));setAdminAccountId(id);},"New API key issued. The previous key has been invalidated; copy and securely share the new key.");}
 async function adjustBalance(id:string,operation:"credit"|"debit"){const accountId=id.trim();if(!accountId){setError("Enter the Account ID returned when the demo account was created; do not use its demo API key here.");return;}const amount=prompt(`Amount to ${operation} (USD)`);if(!amount)return;await action(async()=>{await api.post(`/accounts/${encodeURIComponent(accountId)}/balance`,{amount,operation},"admin");const list=await api.get("/accounts","admin");setAdminAccounts(list.accounts||[]);},"Balance updated.");}
 async function reactivateAccount(id:string){const accountId=id.trim();if(!accountId)return;await action(async()=>{await api.post(`/accounts/${encodeURIComponent(accountId)}/reactivate`,{},"admin");const list=await api.get("/accounts","admin");setAdminAccounts(list.accounts||[]);},"Account reactivated. Balance and trade history were preserved.");}
 async function loadWallets(){
  const result=await api.get("/wallets",role==="admin"?"admin":"user");
  setWallets(result.wallets||[]);
 }
 async function loadTransactions(){
  const query=new URLSearchParams();if(transactionTypeFilter!=="all")query.set("type",transactionTypeFilter);if(role==="admin"&&transactionStatusFilter!=="all")query.set("status",transactionStatusFilter);
  const path=role==="admin"?"/admin/transactions?"+query.toString():"/transactions?"+query.toString();
  const result=await api.get(path,role==="admin"?"admin":"user");setTransactions(result.transactions||[]);
 }
 async function submitFunding(kind:"deposit"|"withdrawal"){
  await action(async()=>{if(!selectedWalletId)throw new Error("Select an active wallet first.");const amount=fundingAmount.trim();if(!amount||!Number.isFinite(Number(amount))||Number(amount)<=0)throw new Error("Enter a valid amount.");
   if(kind==="deposit")await api.post("/transactions/deposit",{wallet_id:selectedWalletId,amount});
   else{if(!withdrawalAddress.trim())throw new Error("Enter your destination wallet address.");await api.post("/transactions/withdrawal",{wallet_id:selectedWalletId,amount,destination_address:withdrawalAddress.trim()});setAccount(await api.get("/account"));}
   setFundingAmount("");setWithdrawalAddress("");await loadTransactions();
  },kind==="deposit"?"Deposit request submitted for administrator review.":"Withdrawal submitted; the amount has been deducted from your balance.");
 }
 async function updateDepositHash(item:any){const value=prompt("Enter the transaction hash:",item.txHash||"");if(value===null)return;await action(async()=>{await api.patch("/transactions/"+encodeURIComponent(item.id)+"/tx-hash",{tx_hash:value.trim()});await loadTransactions();},"Transaction hash updated.");}
 async function updateTransactionStatus(item:any,status:"processing"|"completed"|"rejected"){if(!confirm("Change transaction status to "+status+"?"))return;await action(async()=>{await api.patch("/admin/transactions/"+encodeURIComponent(item.id),{status},"admin");await loadTransactions();const list=await api.get("/accounts","admin");setAdminAccounts(list.accounts||[]);}, "Transaction marked "+status+".");}
 function resetWalletDraft(){
  setWalletDraft({name:"",currency:"USDT",network:"TRC20",wallet_address:"",image_url:"",is_active:true,display_order:wallets.length});
  setEditingWalletId(null);
 }
 async function saveWallet(){
  await action(async()=>{
   const payload={...walletDraft,image_url:walletDraft.image_url||null};
   if(editingWalletId)await api.patch("/wallets/"+encodeURIComponent(editingWalletId),payload,"admin");
   else await api.post("/wallets",payload,"admin");
   await loadWallets();
   resetWalletDraft();
  },"Wallet saved.");
 }
 function editWallet(item:any){setEditingWalletId(item.id);setWalletDraft({...item});}
 async function removeWallet(id:string){
  if(!confirm("Delete this wallet destination?"))return;
  await action(async()=>{
   await api.delete("/wallets/"+encodeURIComponent(id),"admin");
   await loadWallets();
   if(editingWalletId===id)resetWalletDraft();
  },"Wallet deleted.");
 }
 async function runSmoke(){
  // Read-only administrator diagnostics plus explicit role-isolation checks.
  // Customer business routes are expected to reject an administrator identity.
  const cases=[
   {name:"Health",path:"/health",expected:200,role:"admin" as const},
   {name:"Readiness",path:"/ready",expected:200,role:"admin" as const},
   {name:"Admin account directory",path:"/accounts",expected:200,role:"admin" as const},
   {name:"Admin audit log",path:"/admin/audit?limit=10",expected:200,role:"admin" as const},
   {name:"Current admin identity",path:"/auth/me",expected:200,role:"admin" as const},
   {name:"Instrument role isolation",path:"/instruments",expected:403,role:"user" as const},
   {name:"Account role isolation",path:"/account",expected:403,role:"user" as const},
   {name:"Quotes role isolation",path:"/quotes",expected:403,role:"user" as const},
   {name:"Orders role isolation",path:"/orders",expected:403,role:"user" as const},
   {name:"Positions role isolation",path:"/positions",expected:403,role:"user" as const},
   {name:"History role isolation",path:"/history?limit=1",expected:403,role:"user" as const},
   {name:"WebSocket ticket role isolation",path:"/ws/ticket",method:"POST",expected:403,role:"user" as const}
  ];
  const out=await Promise.all(cases.map(async test=>{
   const start=performance.now();
   try{
    await api.request(test.path,{method:("method" in test?test.method:"GET")},test.role);
    const status=200;
    return {name:test.name,path:test.path,ok:status===test.expected,status,expected:test.expected,ms:Math.round(performance.now()-start),error:status===test.expected?undefined:`Expected HTTP ${test.expected}, received ${status}`};
   }catch(e){
    const status=e instanceof ApiError?e.status:0;
    return {name:test.name,path:test.path,ok:status===test.expected,status,expected:test.expected,ms:Math.round(performance.now()-start),error:status===test.expected?undefined:String(e)};
   }
  }));
  setTestResults(out);
  setNotice(`Read-only API suite completed: ${out.filter(x=>x.ok).length}/${out.length} checks passed.`);
 }
 async function sendRaw(){await action(async()=>{const opts:RequestInit={method:rawMethod};if(rawMethod!=="GET"&&rawMethod!=="DELETE")opts.body=rawBody;setRawResult(await api.request(rawPath,opts,"admin"));},"API request completed.");}
 const allNav:[Tab,string,any][]=[["overview","Overview",LayoutDashboard],["profile","Profile",UserRound],["trade","Trade",BarChart3],["positions","Positions",BriefcaseBusiness],["history","Trade history",History],["deposit","Deposit",ArrowDownLeft],["withdrawal","Withdrawal",ArrowUpRight],["transactions",role==="admin"?"Transactions":"Transaction history",History],["account","Account settings",SlidersHorizontal],["admin","Admin console",Shield],["tests","Test center",Activity],["api","API explorer",Code2]];const nav=role==="admin"?allNav.filter(([id])=>["admin","account","transactions","tests","api"].includes(id as string)):allNav.filter(([id])=>["profile","trade","positions","history","deposit","withdrawal","transactions"].includes(id as string));
 return <div className="shell"><aside className="sidebar"><div className="brand"><div className="brandmark">B</div><div><b>BIQUOTE</b><small>TRADING TERMINAL</small></div></div><div className="connection"><span className={health?.status==="ok"?"dot":"dot warn"}/><span>Backend {health?.status||"checking"}</span><span className="push">{wsState==="connected"?<Wifi size={14}/>:<WifiOff size={14}/>}</span></div><div className="navlabel">WORKSPACE</div>{nav.map(([id,label,Icon])=><button key={id} className={tab===id?"navitem active":"navitem"} onClick={()=>setTab(id)}><Icon size={17}/>{label}<ChevronRight size={14} className="push"/></button>)}<div className="sidebarfoot"><small>DEMO ENVIRONMENT</small><span>Local API · {base.replace(/^https?:\/\//,"")}</span></div></aside>
 <main className="main"><header className="topbar"><div><span className="eyebrow">TRADING PLATFORM / {tab.toUpperCase()}</span><h1>{nav.find(x=>x[0]===tab)?.[1]}</h1></div><div className="topactions"><span className={wsState==="connected"?"pill good":"pill"}>{wsState==="connected"?"LIVE EVENTS":"OFFLINE"}</span><button className="iconbtn" onClick={()=>refresh()} title="Refresh"><RefreshCw size={17}/></button><button className="secondary" onClick={onLogout}> <LogOut size={15}/> Sign out</button></div></header>
 {error&&<div className="alert error"><XCircle size={17}/>{error}</div>}{notice&&<div className="alert success"><CheckCircle2 size={17}/>{notice}</div>}
 <section className="credentials panel" style={{display:"none"}}><div className="sectionhead"><div><b>Connection & access</b><p>Connect this terminal to your running FastAPI service.</p></div><span className="pill">{busy?"WORKING":"READY"}</span></div><div className="connectgrid"><label>API base URL<input value={base} onChange={e=>setBase(e.target.value)} placeholder="http://127.0.0.1:8000"/></label><label>Demo account key<div className="secretfield"><input type={showAccountKey?"text":"password"} value={accountKey} onChange={e=>setAccountKey(e.target.value)} placeholder="X-API-Key / X-Demo-Key" autoComplete="off"/><button className="iconbtn secret-toggle" type="button" onClick={()=>setShowAccountKey(value=>!value)} aria-label={showAccountKey?"Hide demo account key":"Show demo account key"} title={showAccountKey?"Hide key":"Show key"}>{showAccountKey?<EyeOff size={15}/>:<Eye size={15}/>}</button></div></label><label>Admin key<input type="password" value={adminKey} onChange={e=>setAdminKey(e.target.value)} placeholder="X-Admin-Key"/></label><button className="primary alignend" onClick={()=>{if(accountKey)refresh();}} disabled={busy}>Connect / Refresh</button></div><small className="muted">Keys remain in this page's memory only; they are not written to local storage.</small></section>
 {tab==="overview"&&role==="admin"&&<><div className="statgrid">{[["Balance",account?.balance,"USD",Wallet],["Equity",account?.equity,"USD",Gauge],["Free margin",account?.freeMargin,"USD",CircleDollarSign],["Floating P/L",account?.floatingProfit,"USD",Activity]].map(([label,value,unit,Icon]:any)=><div className="stat panel" key={label}><div className="statlabel"><Icon size={16}/>{label}</div><strong>{authed?money(value):"—"}</strong><small>{unit}</small></div>)}</div><div className="grid2"><div className="panel"><div className="sectionhead"><b>Market watch</b><button className="textbtn" onClick={()=>action(async()=>{const q=await api.get("/quotes");setQuotes(q.quotes);})}>Refresh quotes</button></div><Table heads={["Symbol","Bid","Ask","Market","Freshness"]} rows={quotes.map(q=>[q.symbol,q.bid,q.ask,q.marketState,q.stale?"STALE":"FRESH"])}/></div><div className="panel"><div className="sectionhead"><b>System status</b><button className="textbtn" onClick={()=>void loadAdmin()}>Check</button></div><Status label="Health" value={health?.status||"unknown"} good={health?.status==="ok"}/><Status label="Readiness" value={ready?.status||"unknown"} good={ready?.status==="ready"}/><Status label="Market quotes" value={health?.market_quotes??"—"}/><Status label="WebSocket" value={wsState}/><p className="muted small">Trading readiness requires a connected backend feed, confirmed symbol subscriptions, a loaded instrument catalogue and fresh quotes. The browser chart has its own independent Biquote connection.</p></div></div><div className="panel"><div className="sectionhead"><b>Recent account events</b><span className="muted">{events.length} received</span></div>{events.slice(0,8).map((e,i)=><div className="eventrow" key={i}><span className="eventdot"/><b>{e.event_type||e.type}</b><span className="muted">{e.occurred_at||"live"}</span><code>{e.sequence??""}</code></div>)}</div></>}
 {tab==="profile"&&role==="user"&&<div className="panel">
  <div className="sectionhead"><div><b>My profile</b><p className="muted">Your personal identity and demo trading account information.</p></div><span className={account?.status==="LIQUIDATED"?"pill danger":"pill good"}>{account?.status||"LOADING"}</span></div>
  {account?.status==="LIQUIDATED"&&<div className="alert error"><XCircle size={17}/>Your profile has been liquidated. Trading is disabled for this account. Contact an administrator if you believe this is incorrect.</div>}
  <div className="admin-detail-heading"><div><span className="eyebrow">PERSONAL INFORMATION</span><h3>{user.fullName}</h3><span className="muted">{user.email}</span></div><UserRound size={24}/></div>
  <div className="statgrid compact">
   <div className="stat"><strong>{user.fullName}</strong><small>Full name</small></div>
   <div className="stat"><strong>{user.email}</strong><small>Email address</small></div>
   <div className="stat"><strong>{user.role}</strong><small>Account role</small></div>
   <div className="stat"><strong>{user.accountId||"—"}</strong><small>Trading account ID</small></div>
  </div>
  <hr/>
  <div className="sectionhead"><div><b>Trading account</b><p className="muted">Account details and current financial status.</p></div><Wallet size={18}/></div>
  <div className="statgrid compact">
   <div className="stat"><strong>{account?money(account.balance):"—"} USD</strong><small>Balance</small></div>
   <div className="stat"><strong>{account?money(account.equity):"—"} USD</strong><small>Equity</small></div>
   <div className="stat"><strong>{account?money(account.freeMargin):"—"} USD</strong><small>Free margin</small></div>
   <div className="stat"><strong>{account?.leverage??"—"}:1</strong><small>Leverage</small></div>
   <div className="stat"><strong>{account?.openPositions??"—"}</strong><small>Open positions</small></div>
   <div className="stat"><strong>{account?.pendingOrders??"—"}</strong><small>Pending orders</small></div>
   <div className="stat"><strong>{account?.createdAt?new Date(account.createdAt).toLocaleString():"—"}</strong><small>Account created</small></div>
   <div className="stat"><strong>{account?.status||"—"}</strong><small>Account status</small></div>
  </div>
  <div className="actions"><button className="secondary" disabled={busy} onClick={()=>refresh()}><RefreshCw size={15}/> Refresh profile</button></div>
 </div>}
 {tab==="trade"&&<><div className="statgrid">{[["Balance",account?.balance,Wallet],["Equity",account?.equity,Gauge],["Free margin",account?.freeMargin,CircleDollarSign],["Floating P/L",account?.floatingProfit,Activity]].map(([label,value,Icon]:any)=><div className="stat panel" key={label}><div className="statlabel"><Icon size={16}/>{label}</div><strong>{authed?money(value):"—"}</strong><small>USD</small></div>)}</div><div className="panel chartpanel"><div className="sectionhead"><div><b>{symbol} · {bqSymbolInfo?.description||"Biquote Market"}</b><p className="muted">Browser chart feed · {bqConnection==="live"?"SignalR live":bqConnection} · Trading engine feed: {ready?.status||"checking"}</p></div><div className="chartquote"><strong>{bqTick?.mid??bqTick?.last??"—"}</strong><span>Bid {bqTick?.bid??"—"} · Ask {bqTick?.ask??"—"}</span></div></div><TradeChart symbol={symbol} timeframe={timeframe} onTimeframe={setTimeframe} onSelectPrice={v=>{setPrice(v);setType("limit");}} liveTick={bqTick}/><small className="muted">Click on the chart to set a pending Limit price; then submit the order ticket below. Execution is still validated by your local demo trading engine.</small></div><div className="grid2"><div className="panel"><div className="sectionhead"><b>New order</b><span className="pill">DEMO</span></div><div className="formgrid"><label>Instrument<select value={symbol} onChange={e=>{const next=e.target.value;setSymbol(next);const item=instruments.find((x:any)=>x.symbol===next);if(item&&Number(volume)<Number(item.minVolume))setVolume(String(item.minVolume));}}>{instruments.filter((i:any)=>i.tradable!==false).map(i=><option key={i.symbol}>{i.symbol}</option>)}</select></label><label>Order type<select value={type} onChange={e=>{const nextType=e.target.value;setType(nextType);if(nextType==="market")setPrice("");}}><option value="market">Market</option><option value="limit">Limit</option><option value="stop">Stop</option></select></label><label>Side<select value={side} onChange={e=>setSide(e.target.value)}><option value="buy">Buy</option><option value="sell">Sell</option></select></label><label>Volume<input type="number" min={minVolume} max={maxVolume} step={volumeStep} value={volume} onChange={e=>setVolume(e.target.value)}/></label>{type!=="market"&&<label>Pending price<input value={price} onChange={e=>setPrice(e.target.value)}/></label>}<label>Stop loss<input value={sl} onChange={e=>setSl(e.target.value)} placeholder="Optional"/></label><label>Take profit<input value={tp} onChange={e=>setTp(e.target.value)} placeholder="Optional"/></label><label className="wide">Comment<input value={comment} onChange={e=>setComment(e.target.value)} maxLength={64}/></label></div><p className="muted small">Entry commission: ${Number(volume||0)>0?(Number(volume)*40).toFixed(2):"0.00"} · Maximum order size: 1.00 lot. Pending orders are charged only when filled.</p><button className={side==="buy"?"buybtn":"sellbtn"} disabled={!authed||busy||account?.status==="LIQUIDATED"} onClick={place}>{side==="buy"?"BUY":"SELL"} {symbol}</button>{!authed&&<small className="muted">Connect a demo account key to trade.</small>}</div><div className="panel"><b>Execution safeguards</b><ul className="checklist"><li>Backend validates market state and quote freshness.</li><li>Volume and price precision come from instrument metadata.</li><li>Orders use Idempotency-Key to protect retries.</li><li>Margin and risk checks run in the trading engine.</li></ul><Table heads={["Symbol","Bid","Ask"]} rows={quotes.map(q=>[q.symbol,q.bid,q.ask])}/></div></div></>}
 {tab==="positions"&&<>{account?.status==="LIQUIDATED"&&<div className="alert error"><XCircle size={18}/>Your profile has been liquidated. All open positions have been closed and pending orders cancelled. Trading is disabled. Please contact an administrator for assistance.</div>}<div className="statgrid">{[["Balance",account?.balance,Wallet],["Equity",account?.equity,Gauge],["Free margin",account?.freeMargin,CircleDollarSign],["Floating P/L",account?.floatingProfit,Activity]].map(([label,value,Icon]:any)=><div className="stat panel" key={label}><div className="statlabel"><Icon size={16}/>{label}</div><strong className={label==="Floating P/L"?(Number(value)>=0?"pnl-positive":"pnl-negative"):""}>{authed?money(value):"—"}</strong><small>USD</small></div>)}</div><div className="panel"><div className="sectionhead"><div><b>Positions ({positions.length+orders.length})</b><p className="muted">Open positions and pending orders · managed together in one list</p></div><div className="actions"><button className="textbtn" disabled={!authed||busy} onClick={()=>refresh()}>Refresh</button><button className="danger" disabled={!authed||account?.status==="LIQUIDATED"||!positions.length||busy} onClick={()=>{if(confirm("Close all open positions?"))action(async()=>{await api.post("/positions/close-all");await refresh();},"Close-all submitted.");}}>Close all</button></div></div><Table heads={["ID","Status","Symbol","Side","Type","Volume","Entry / Trigger","Current","Floating P/L","Margin","SL","TP","Actions"]} rows={[...positions.map(p=>[p.id,<span className="pill good">OPEN</span>,p.symbol,p.side,p.type??"Market",p.volume,p.openPrice,p.currentPrice,<span className={"position-pnl "+(p.profit==null?"pnl-muted":Number(p.profit)>=0?"pnl-positive":"pnl-negative")}>{p.profit==null?"—":`${Number(p.profit)>0?"+":""}${money(p.profit)} USD`}</span>,p.margin,p.stopLoss??"—",p.takeProfit??"—",<span className="actions"><button className="mini" disabled={account?.status==="LIQUIDATED"} onClick={()=>openEditor("position",p)}>Edit SL/TP</button><button className="mini dangertext" disabled={account?.status==="LIQUIDATED"} onClick={()=>closePosition(p.id)}>Close</button></span>]),...orders.map(o=>[o.id,<span className="pill">PENDING</span>,o.symbol,o.side,o.type,o.volume,o.price,"—","—","—",o.stopLoss??"—",o.takeProfit??"—",<span className="actions"><button className="mini" disabled={busy||account?.status==="LIQUIDATED"} onClick={()=>openEditor("order",o)}>Edit</button><button className="mini dangertext" disabled={busy||account?.status==="LIQUIDATED"} onClick={()=>{if(confirm("Cancel this pending order?"))action(async()=>{await api.delete("/orders/"+o.id);await refresh();},"Pending order cancelled.");}}>Cancel</button></span>])]}/></div></>} {tab==="wallets"&&role==="user"&&<section className="panel">
  <div className="sectionhead"><div><b>Deposit wallets</b><p className="muted">Wallet details are displayed for reference only. No deposits, withdrawals or transactions are available here.</p></div><Wallet size={18}/></div>
  {wallets.length?<div className="admin-detail-grid">{wallets.map((item:any)=><article className="admin-detail-card" key={item.id}>
   {item.image_url&&<img src={item.image_url} alt={item.name} style={{width:64,height:64,objectFit:"contain"}}/>}
   <h4>{item.name}</h4><Status label="Currency" value={item.currency}/><Status label="Network" value={item.network}/>
   <code style={{overflowWrap:"anywhere"}}>{item.wallet_address}</code>
  </article>)}</div>:<Empty text="No active wallet destinations are available yet."/>}
 </section>}
 {tab==="wallets"&&role==="admin"&&<section className="panel">
  <div className="sectionhead"><div><b>Wallet management</b><p className="muted">Only administrators can add, edit or delete deposit destinations.</p></div><button className="secondary" onClick={resetWalletDraft}>New wallet</button></div>
  <div className="formgrid">
   <label>Name<input value={walletDraft.name} onChange={e=>setWalletDraft((v:any)=>({...v,name:e.target.value}))}/></label>
   <label>Currency<input value={walletDraft.currency} onChange={e=>setWalletDraft((v:any)=>({...v,currency:e.target.value}))}/></label>
   <label>Network<input value={walletDraft.network} onChange={e=>setWalletDraft((v:any)=>({...v,network:e.target.value}))}/></label>
   <label className="wide">Wallet address<input value={walletDraft.wallet_address} onChange={e=>setWalletDraft((v:any)=>({...v,wallet_address:e.target.value}))}/></label>
   <label className="wide">Image URL (optional)<input value={walletDraft.image_url||""} onChange={e=>setWalletDraft((v:any)=>({...v,image_url:e.target.value}))}/></label>
   <label>Display order<input type="number" value={walletDraft.display_order} onChange={e=>setWalletDraft((v:any)=>({...v,display_order:Number(e.target.value)}))}/></label>
   <label>Active<input type="checkbox" checked={!!walletDraft.is_active} onChange={e=>setWalletDraft((v:any)=>({...v,is_active:e.target.checked}))}/></label>
  </div>
  <div className="actions"><button className="primary" disabled={busy} onClick={saveWallet}>{editingWalletId?"Save wallet":"Create wallet"}</button>{editingWalletId&&<button className="secondary" onClick={resetWalletDraft}>Cancel edit</button>}</div>
  <hr/>
  <Table heads={["Name","Currency","Network","Address","Active","Order","Actions"]} rows={wallets.map((item:any)=>[
   item.name,item.currency,item.network,<code style={{overflowWrap:"anywhere"}}>{item.wallet_address}</code>,
   item.is_active?"Yes":"No",item.display_order,
   <span className="actions"><button className="mini" onClick={()=>editWallet(item)}>Edit</button><button className="mini dangertext" onClick={()=>removeWallet(item.id)}>Delete</button></span>
  ])}/>
 </section>}
 {tab==="history"&&<div className="panel"><div className="sectionhead"><b>Closed trades ({history.length})</b><button className="textbtn" onClick={()=>refresh()}>Refresh</button></div><Table heads={["Deal ID","Position","Symbol","Side","Volume","Open","Close","Profit","Commission","Net P/L","Reason","Closed"]} rows={history.map(x=>[x.id,x.positionId,x.symbol,x.side,x.volume,x.openPrice,x.closePrice,x.profit,x.commission??"0",x.netProfit??x.profit,x.reason,x.closeTime])}/></div>}
 {tab==="account"&&role==="admin"&&<div className="panel"><div className="sectionhead"><div><b>Selected customer account settings</b><p className="muted">These settings apply only to the customer account selected below. Global defaults remain separate.</p></div><SlidersHorizontal size={18}/></div><label>Select customer account<select value={adminAccountId} onChange={e=>setAdminAccountId(e.target.value)}><option value="">Choose an account…</option>{adminAccounts.map((item:any)=><option key={item.id} value={item.id}>{item.name||"Unnamed account"} · {item.id}</option>)}</select></label>{selectedAdminAccount?<><div className="admin-detail-heading"><div><span className="eyebrow">CUSTOMER ACCOUNT</span><h3>{selectedAdminAccount.name||"Unnamed account"}</h3><code>{selectedAdminAccount.id}</code></div><span className="pill">{selectedAdminAccount.status||"ACTIVE"}</span></div><div className="statgrid compact"><div className="stat"><strong>{money(selectedAdminAccount.balance)}</strong><small>Balance · USD</small></div><div className="stat"><strong>{selectedAdminAccount.leverage}:1</strong><small>Leverage</small></div><div className="stat"><strong>{selectedAdminAccount.stopOutLevel}%</strong><small>Stop-out</small></div><div className="stat"><strong>{selectedAdminAccount.marginCallLevel}%</strong><small>Margin call</small></div></div><hr/><AccountSettings api={api} done={loadAdmin} account={selectedAdminAccount} path={`/accounts/${encodeURIComponent(selectedAdminAccount.id)}/settings`} role="admin"/></>:<Empty text="Select a customer account to edit its settings."/>}</div>}
 {tab==="admin"&&<section className="admin-console">
  <div className="admin-intro"><div><span className="eyebrow">CONTROL CENTER</span><h2>Account administration</h2><p className="muted">Create demo accounts, manage access and inspect account activity. Each workflow is kept in its own section.</p></div><div className="admin-count"><span>DEMO ACCOUNTS</span><strong>{adminAccounts.length}</strong><small>registered in this engine</small></div></div>
  <div className="admin-workspace">
   <section className="panel admin-create"><div className="admin-section-title"><div><span className="admin-step">01</span><div><h3>Create demo account</h3><p className="muted">Set the account name and initial virtual balance.</p></div></div><span className="pill">NEW ACCOUNT</span></div><div className="admin-create-fields"><label>Account name<input value={newName} onChange={e=>setNewName(e.target.value)} placeholder="e.g. Demo account"/></label><label>Starting balance (USD)<input type="number" min="0" value={newBalance} onChange={e=>setNewBalance(e.target.value)}/></label><label>Leverage<select value={newLeverage} onChange={e=>setNewLeverage(e.target.value)}>{[100,200,300,400,500,1000].map(v=><option key={v} value={v}>1:{v}</option>)}</select></label><label>Stop-out level (%)<input type="number" min="0" value={newStopOut} onChange={e=>setNewStopOut(e.target.value)}/></label><label>Margin-call level (%)<input type="number" min="0" value={newMarginCall} onChange={e=>setNewMarginCall(e.target.value)}/></label></div><button className="primary admin-primary" disabled={!admin||busy} onClick={createAccount}>Create demo account</button>{createdKey&&<div className="keybox admin-created-key"><div><b>Account created successfully</b><p className="muted">Copy and store these credentials now. The demo API key is shown only once.</p></div><span className="admin-key-label">ACCOUNT ID</span><code>{adminAccountId}</code><button className="secondary" onClick={()=>void copyText(adminAccountId,setNotice,setError)}>Copy account ID</button><span className="admin-key-label">ONE-TIME DEMO API KEY</span><code>{createdKey}</code><button className="secondary" onClick={()=>void copyText(createdKey,setNotice,setError)}>Copy demo key</button></div>}</section>
   <section className="panel admin-tools"><div className="admin-section-title"><div><span className="admin-step">02</span><div><h3>Account actions</h3><p className="muted">Choose an account before applying an administrative action.</p></div></div></div><label>Selected account ID<input value={adminAccountId} onChange={e=>setAdminAccountId(e.target.value)} placeholder="Select from the directory below or paste UUID"/></label><div className="admin-action-grid"><button className="secondary" disabled={!admin||!adminAccountId.trim()||busy} onClick={()=>adjustBalance(adminAccountId,"credit")}><ArrowDownLeft size={15}/> Credit balance</button><button className="secondary" disabled={!admin||!adminAccountId.trim()||busy} onClick={()=>adjustBalance(adminAccountId,"debit")}><ArrowUpRight size={15}/> Debit balance</button><button className="secondary" disabled={!admin||!adminAccountId.trim()||busy} onClick={()=>rotateAccountKey(adminAccountId)}><KeyRound size={15}/> Rotate API key</button><button className="danger" disabled={!admin||!adminAccountId.trim()||busy} onClick={()=>{const id=encodeURIComponent(adminAccountId.trim());if(confirm("Revoke account?"))action(async()=>{await api.delete("/accounts/"+id,"admin");setAdminAccounts(old=>old.filter((item:any)=>item.id!==adminAccountId));setAdminAccountId("");},"Account revoked.");}}><Trash2 size={15}/> Revoke account</button></div></section>
  </div>
  <section className="panel admin-directory"><div className="admin-section-title admin-directory-head"><div><span className="admin-step">03</span><div><h3>Demo account directory</h3><p className="muted">A focused overview. Select an account to open its full record below.</p></div></div><button className="secondary" disabled={!admin||busy} onClick={loadAdmin}><RefreshCw size={14}/> Refresh directory</button></div><Table heads={["Account","Account ID","Balance / Equity","Positions / Orders","Last API use","Status","Actions"]} rows={adminAccounts.map((item:any)=>[<div className="admin-account-name"><b>{item.name||"Unnamed account"}</b><small>{item.createdAt||"Creation date unavailable"}</small></div>,<code className="admin-id">{item.id}</code>,<div className="admin-money"><b>{money(item.balance)}</b><small>Equity {money(item.equity)}</small></div>,<div className="admin-activity"><b>{item.openPositions??0} open</b><small>{item.pendingOrders??0} pending</small></div>,item.credential?.lastUsedAt||"—",<span className="pill">{item.status||"ACTIVE"}</span>,<div className="actions"><button className="mini" onClick={()=>setAdminAccountId(item.id)}>View details</button><button className="mini key-action" disabled={!admin||busy} onClick={()=>rotateAccountKey(item.id)}>Rotate key</button></div>])}/></section>
  {selectedAdminAccount&&<section className="panel admin-detail"><div className="admin-detail-heading"><div><span className="eyebrow">ACCOUNT RECORD</span><h3>{selectedAdminAccount.name||"Unnamed account"}</h3><code>{selectedAdminAccount.id}</code></div><button className="secondary" onClick={()=>setAdminAccountId("")}><XCircle size={14}/> Close record</button></div>
   <div className="statgrid admin-metrics">{[["Balance",selectedAdminAccount.balance],["Equity",selectedAdminAccount.equity],["Used margin",selectedAdminAccount.margin],["Free margin",selectedAdminAccount.freeMargin],["Floating P/L",selectedAdminAccount.floatingProfit],["Margin level",selectedAdminAccount.marginLevel==null?"—":selectedAdminAccount.marginLevel+"%"]].map(([label,value]:any)=><div className="stat" key={label}><div className="statlabel">{label}</div><strong>{value==="—"?"—":money(value)}</strong><small>{label==="Margin level"?"": "USD"}</small></div>)}</div><section className="admin-detail-card account-settings-inline"><div className="sectionhead"><div><h4>Customer account settings</h4><p className="muted">Edit this customer account directly from its detail view. Global defaults remain unchanged.</p></div><SlidersHorizontal size={18}/></div><AccountSettings api={api} done={loadAdmin} account={selectedAdminAccount} path={`/accounts/${encodeURIComponent(selectedAdminAccount.id)}/settings`} role="admin"/></section>
   
   <section className="admin-detail-card balance-history-card"><div className="sectionhead"><div><h4>Balance history & financial ledger</h4><p className="muted">Deposits, withdrawals, trading commissions and realized P/L for this account.</p></div><span className="pill">USD LEDGER</span></div>
    {balanceHistoryLoading?<Empty text="Loading financial history…"/>:balanceHistory?.error?<div className="alert error">Could not load balance history: {balanceHistory.error}</div>:balanceHistory?<><div className="statgrid compact">
     <div className="stat"><strong>{balanceHistory.initialBalance==null?"Unavailable":money(balanceHistory.initialBalance)}</strong><small>Initial balance · USD</small></div>
     <div className="stat"><strong>{money(balanceHistory.deposits)}</strong><small>Total deposits · USD</small></div>
     <div className="stat"><strong>{money(balanceHistory.withdrawals)}</strong><small>Total withdrawals · USD</small></div>
     <div className="stat"><strong>{money(balanceHistory.commissions)}</strong><small>Commissions charged · USD</small></div>
     <div className="stat"><strong>{money(balanceHistory.realizedProfit)}</strong><small>Realized trade P/L · USD</small></div>
     <div className="stat"><strong>{money(balanceHistory.liquidationDeficit||"0")}</strong><small>Liquidation deficit absorbed · USD</small></div>
     <div className="stat"><strong>{money(balanceHistory.currentBalance)}</strong><small>Current balance · USD</small></div>
    </div>{!balanceHistory.initialBalanceAvailable&&<div className="alert error">The original balance is unavailable for this legacy account because no account-creation ledger event exists. No value has been estimated.</div>}
    <div className="balance-history-list">{(balanceHistory.records||[]).map((r:any)=><article className={`balance-history-row ${r.direction||"neutral"}`} key={r.sequence}><div className="balance-history-main"><div className="balance-history-title"><span className="balance-history-arrow">{r.direction==="positive"?"↗":r.direction==="negative"?"↘":"↔"}</span><strong>{r.balanceBefore==null?"—":money(r.balanceBefore)} <span className="balance-history-to">→</span> {r.balanceAfter==null?"—":money(r.balanceAfter)}</strong><b className="balance-history-amount">{r.amount==null?"—":`${Number(r.amount)>0?"+":Number(r.amount)<0?"−":""}${money(Math.abs(Number(r.amount)))}`}</b></div><div className="balance-history-meta"><span>{r.label||r.type}</span><time>{new Date(r.occurredAt).toLocaleString()}</time>{r.details&&<small>{r.details}</small>}</div></div><code className="balance-history-ref">{r.aggregateId||`Event #${r.sequence}`}</code></article>)}</div></>:<Empty text="Select an account to view its financial history."/>}</section>
   <div className="admin-detail-grid"><div className="admin-detail-card"><h4>Profile & risk settings</h4><Status label="Account status" value={selectedAdminAccount.status||"ACTIVE"}/><Status label="Currency" value={selectedAdminAccount.currency}/><Status label="Leverage" value={"1:"+selectedAdminAccount.leverage}/><Status label="Stop-out" value={selectedAdminAccount.stopOutLevel+"%"}/><Status label="Margin call" value={selectedAdminAccount.marginCallLevel+"%"}/><Status label="Created" value={selectedAdminAccount.createdAt}/><Status label="Last API use" value={selectedAdminAccount.credential?.lastUsedAt}/><Status label="Credential status" value={selectedAdminAccount.credential?.status}/>{selectedAdminAccount.status==="LIQUIDATED"&&<button className="primary" disabled={!admin||busy} onClick={()=>reactivateAccount(selectedAdminAccount.id)}>Reactivate account</button>}{revealedAccountKeys[selectedAdminAccount.id]?<div className="keybox account-keybox"><b>Replacement demo API key</b><code>{revealedAccountKeys[selectedAdminAccount.id]}</code><button className="secondary" onClick={()=>void copyText(revealedAccountKeys[selectedAdminAccount.id],setNotice,setError)}>Copy API key</button><small className="muted">The previous key is invalidated. This key is held only in page memory.</small></div>:<div className="key-hint"><p className="muted">Stored credentials are one-way hashed. Rotate the key to issue a replacement.</p><button className="secondary" disabled={!admin||busy} onClick={()=>rotateAccountKey(selectedAdminAccount.id)}>Issue replacement key</button></div>}</div>
    <div className="admin-detail-card"><h4>Open positions <span>{selectedAdminAccount.positions?.length||0}</span></h4><Table heads={["Symbol","Side","Volume","Entry","Current","P/L","Margin"]} rows={(selectedAdminAccount.positions||[]).map((p:any)=>[p.symbol,p.side,p.volume,p.openPrice,p.currentPrice,p.profit,p.margin])}/></div>
    <div className="admin-detail-card"><h4>Pending orders <span>{selectedAdminAccount.orders?.length||0}</span></h4><Table heads={["Symbol","Side","Type","Volume","Price","Created"]} rows={(selectedAdminAccount.orders||[]).map((o:any)=>[o.symbol,o.side,o.type,o.volume,o.price,o.createdAt])}/></div>
    <div className="admin-detail-card"><h4>Trade history <span>{selectedAdminAccount.history?.length||0}</span></h4><Table heads={["Deal","Symbol","Side","Volume","Open","Close","Net P/L","Closed"]} rows={(selectedAdminAccount.history||[]).map((h:any)=>[h.id,h.symbol,h.side,h.volume,h.openPrice,h.closePrice,h.netProfit??h.profit,h.closeTime])}/></div>
   </div><details className="admin-events"><summary>Recent account events <span>{selectedAdminAccount.events?.length||0} · latest 50</span></summary><Table heads={["Sequence","Event","Time","Aggregate","Payload"]} rows={(selectedAdminAccount.events||[]).slice().reverse().map((event:any)=>[event.sequence,event.type,event.occurredAt,event.aggregateId,JSON.stringify(event.payload)])}/></details>
  </section>}
 </section>}
 {tab==="tests"&&<div className="panel"><div className="sectionhead"><div><b>API smoke test suite</b><p className="muted">Read-only checks against the currently connected backend.</p></div><button className="primary" disabled={busy||!admin} onClick={runSmoke}><Play size={15}/> Run smoke tests</button></div>{testResults.length>0?<><div className="statgrid compact"><div className="stat"><strong>{testResults.filter(x=>x.ok).length}</strong><small>Passed</small></div><div className="stat"><strong>{testResults.filter(x=>!x.ok).length}</strong><small>Failed</small></div><div className="stat"><strong>{testResults.reduce((n,x)=>n+x.ms,0)} ms</strong><small>Total duration</small></div></div><Table heads={["Test","Endpoint","Result","HTTP","Time"]} rows={testResults.map(x=>[x.name,x.path,x.ok?"PASS":"FAIL",x.status,x.ms+" ms"])}/>{testResults.filter(x=>!x.ok).map((x,i)=><pre key={i}>{x.name}: {x.error}</pre>)}</>:<Empty text="No test run yet. Connect a demo account, then run the smoke suite."/>}<hr/><b>Available coverage</b><div className="taglist">{["Admin health","Admin readiness","Admin account directory","Admin audit","Admin identity","Instrument role isolation","Account role isolation","Quotes role isolation","Orders role isolation","Positions role isolation","History role isolation","WebSocket role isolation"].map(x=><span key={x}>{x}</span>)}</div><p className="muted small">The smoke suite is read-only. Mutating scenarios are kept separate to avoid creating or closing trades unexpectedly.</p></div>}
 {tab==="api"&&<div className="panel"><div className="sectionhead"><div><b>API explorer</b><p className="muted">Send requests to the actual FastAPI routes.</p></div><Code2/></div><div className="formgrid"><label>Method<select value={rawMethod} onChange={e=>setRawMethod(e.target.value)}>{["GET","POST","PATCH","DELETE"].map(x=><option key={x}>{x}</option>)}</select></label><label className="wide">Path<input value={rawPath} onChange={e=>setRawPath(e.target.value)}/></label><label className="wide">JSON body<textarea rows={7} value={rawBody} onChange={e=>setRawBody(e.target.value)}/></label></div><button className="primary" disabled={busy} onClick={sendRaw}>Send request</button>{rawResult!==null&&<pre>{JSON.stringify(rawResult,null,2)}</pre>}<div className="taglist">{["/health","/ready","/instruments","/quotes","/account","/orders","/positions","/history","/ws/ticket","/accounts"].map(x=><button key={x} onClick={()=>setRawPath(x)}>{x}</button>)}</div></div>}
 {editor&&<div className="modal-backdrop" role="presentation" onMouseDown={e=>{if(e.target===e.currentTarget)setEditor(null);}}><section className="trade-modal" role="dialog" aria-modal="true" aria-labelledby="editor-title"><header className="trade-modal-head"><div><strong id="editor-title">{String(editor.item.symbol||"").toUpperCase()} {editor.item.side==="buy"?"Buy":"Sell"}</strong><span>{editor.kind==="order"?"Pending order · Edit":"Open position · Edit"}</span></div><button className="iconbtn" onClick={()=>setEditor(null)} aria-label="Close editor"><XCircle size={18}/></button></header><div className="trade-modal-body"><div className="editor-meta"><span>Ticket ID</span><b>{editor.item.id}</b></div>{editor.kind==="order"&&<><label>Entry / trigger price<div className="stepper"><button type="button" onClick={()=>setEditorDraft((d:any)=>({...d,price:String(Math.max(0,Number(d.price||0)-0.01))}))}>−</button><input type="number" step="0.01" value={editorDraft.price} onChange={e=>setEditorDraft((d:any)=>({...d,price:e.target.value}))}/><button type="button" onClick={()=>setEditorDraft((d:any)=>({...d,price:String(Number(d.price||0)+0.01)}))}>+</button></div></label><label>Size / volume<div className="stepper"><button type="button" onClick={()=>setEditorDraft((d:any)=>({...d,volume:String(Math.max(0,Number(d.volume||0)-0.01))}))}>−</button><input type="number" min="0" step="0.01" value={editorDraft.volume} onChange={e=>setEditorDraft((d:any)=>({...d,volume:e.target.value}))}/><button type="button" onClick={()=>setEditorDraft((d:any)=>({...d,volume:String(Number(d.volume||0)+0.01)}))}>+</button></div></label></>}{editor.kind==="position"&&<div className="editor-meta"><span>Position size</span><b>{editor.item.volume}</b></div>}<label>Take profit<div className="stepper"><button type="button" onClick={()=>setEditorDraft((d:any)=>({...d,takeProfit:""}))}>−</button><input type="number" step="0.01" placeholder="0.00 · disabled" value={editorDraft.takeProfit} onChange={e=>setEditorDraft((d:any)=>({...d,takeProfit:e.target.value}))}/><span className="stepper-hint">+</span></div></label><label>Stop loss<div className="stepper"><button type="button" onClick={()=>setEditorDraft((d:any)=>({...d,stopLoss:""}))}>−</button><input type="number" step="0.01" placeholder="0.00 · disabled" value={editorDraft.stopLoss} onChange={e=>setEditorDraft((d:any)=>({...d,stopLoss:e.target.value}))}/><span className="stepper-hint">+</span></div></label><small className="muted">Leave a field empty to remove that protection level. Final validation is performed by the trading engine.</small></div><footer className="trade-modal-actions"><button className="secondary" onClick={()=>setEditor(null)}>Cancel</button><button className="primary" disabled={busy} onClick={async()=>{await action(async()=>{if(editor.kind==="order"){await api.patch("/orders/"+editor.item.id,{price:editorDraft.price||null,volume:editorDraft.volume||null,stopLoss:editorDraft.stopLoss||null,takeProfit:editorDraft.takeProfit||null});}else{await api.patch("/positions/"+editor.item.id,{stopLoss:editorDraft.stopLoss||null,takeProfit:editorDraft.takeProfit||null});}await refresh();setEditor(null);},"Changes saved.");}}>Submit changes</button></footer></section></div>}
 <nav className="mobile-nav">{nav.filter(([id])=>role==="admin"?["transactions","admin"].includes(id as string):["trade","positions","deposit","withdrawal","transactions"].includes(id as string)).map(([id,label,Icon])=><button key={id} className={tab===id?"active":""} onClick={()=>setTab(id)}><Icon size={18}/><span>{label==="Transaction history"?"History":label}</span></button>)}</nav>
 <footer>BIQUOTE TRADING · API-driven demo environment · Financial actions are executed by the backend.</footer></main></div>;
 async function closePosition(id:string){const volume=prompt("Volume to close (leave blank for full close):");if(volume===null)return;await action(async()=>{await api.post("/positions/"+id+"/close",volume.trim()?{volume}:{},"user",createRequestId());await refresh();},"Position close request completed.");}
 function openEditor(kind:"position"|"order",item:any){setEditor({kind,item});setEditorDraft({price:String(item.price??""),volume:String(item.volume??""),stopLoss:String(item.stopLoss??""),takeProfit:String(item.takeProfit??"")});}
 
}

function createRequestId():string{const c=globalThis.crypto;if(c?.randomUUID)return c.randomUUID();if(c?.getRandomValues){const bytes=new Uint8Array(16);c.getRandomValues(bytes);bytes[6]=(bytes[6]&0x0f)|0x40;bytes[8]=(bytes[8]&0x3f)|0x80;const h=Array.from(bytes,b=>b.toString(16).padStart(2,"0"));return `${h.slice(0,4).join("")}-${h.slice(4,6).join("")}-${h.slice(6,8).join("")}-${h.slice(8,10).join("")}-${h.slice(10).join("")}`;}return `req-${Date.now().toString(36)}-${Math.random().toString(36).slice(2)}-${Math.random().toString(36).slice(2)}`;}

async function copyText(value:string,setNotice:(s:string)=>void,setError:(s:string)=>void){
 try{
  if(navigator.clipboard?.writeText){
   await navigator.clipboard.writeText(value);
  }else{
   const field=document.createElement("textarea");
   field.value=value;field.setAttribute("readonly","");
   field.style.position="fixed";field.style.opacity="0";
   document.body.appendChild(field);field.select();
   const copied=document.execCommand("copy");field.remove();
   if(!copied)throw new Error("Clipboard is unavailable. Select and copy the key manually.");
  }
  setError("");setNotice("Demo account key copied.");
 }catch(e){setError(e instanceof Error?e.message:"Unable to copy the key.");}
}

function TradeChart({symbol,timeframe,onTimeframe,onSelectPrice,liveTick}:{symbol:string,timeframe:string,onTimeframe:(v:string)=>void,onSelectPrice:(v:string)=>void,liveTick:any}){
 const host=useRef<HTMLDivElement|null>(null),seriesRef=useRef<any>(null),lastBarRef=useRef<any>(null);
 useEffect(()=>{if(!host.current)return;let active=true;const chart=createChart(host.current,{height:440,layout:{background:{color:"#111a26"},textColor:"#9eacbd"},grid:{vertLines:{color:"#1e2b3b"},horzLines:{color:"#1e2b3b"}},crosshair:{mode:CrosshairMode.Normal},rightPriceScale:{borderColor:"#2a394d"},timeScale:{borderColor:"#2a394d",timeVisible:true,secondsVisible:false}});const candles=chart.addSeries(CandlestickSeries,{upColor:"#e34f5f",downColor:"#718096",borderVisible:false,wickUpColor:"#e34f5f",wickDownColor:"#718096"});seriesRef.current=candles;const resize=()=>chart.applyOptions({width:host.current?.clientWidth||800});resize();window.addEventListener("resize",resize);
  void fetch("https://biquote.io/api/"+encodeURIComponent(symbol)+"/ohlc?interval="+encodeURIComponent(timeframe)+"&limit=500").then(async r=>{if(!r.ok)throw new Error("OHLC HTTP "+r.status);return r.json();}).then(data=>{if(!active)return;const bars=(data.bars||[]).map((v:any)=>({time:Math.floor(new Date(v.openTime).getTime()/1000),open:Number(v.open),high:Number(v.high),low:Number(v.low),close:Number(v.close)})).filter((v:any)=>Number.isFinite(v.time)&&Number.isFinite(v.close)).sort((x:any,y:any)=>x.time-y.time);candles.setData(bars);lastBarRef.current=bars.length?{...bars[bars.length-1]}:null;chart.timeScale().fitContent();}).catch(()=>{});
  chart.subscribeClick(param=>{if(param.point){const p=candles.coordinateToPrice(param.point.y);if(p!==null)onSelectPrice(Number(p).toString());}});
  return()=>{active=false;seriesRef.current=null;lastBarRef.current=null;window.removeEventListener("resize",resize);chart.remove();};
 },[symbol,timeframe]);
 useEffect(()=>{const series=seriesRef.current;if(!series||!liveTick)return;const price=Number(liveTick.mid??liveTick.last??((Number(liveTick.bid)+Number(liveTick.ask))/2));if(!Number.isFinite(price)||price<=0)return;const raw=liveTick.timestamp??liveTick.time??new Date().toISOString();const stamp=typeof raw==="number"?Math.floor(raw):Math.floor(new Date(raw).getTime()/1000);if(!Number.isFinite(stamp))return;const seconds:Record<string,number>={"1m":60,"5m":300,"15m":900,"30m":1800,"1h":3600,"4h":14400,"1d":86400};const bucket=Math.floor(stamp/(seconds[timeframe]||300))*(seconds[timeframe]||300);let bar=lastBarRef.current;if(!bar||bucket>bar.time){bar={time:bucket,open:price,high:price,low:price,close:price};lastBarRef.current=bar;}else if(bucket===bar.time){bar={...bar,high:Math.max(bar.high,price),low:Math.min(bar.low,price),close:price};lastBarRef.current=bar;}else return;try{series.update(bar);}catch{}},[liveTick,timeframe]);
 return <><div className="timeframes">{["1m","5m","15m","30m","1h","4h","1d"].map(v=><button key={v} className={timeframe===v?"active":""} onClick={()=>onTimeframe(v)}>{v.toUpperCase()}</button>)}</div><div className="chartcanvas" ref={host}/></>;
}
function Table({heads,rows}:{heads:string[],rows:any[][]}){return <div className="tablewrap"><table><thead><tr>{heads.map(h=><th key={h}>{h}</th>)}</tr></thead><tbody>{rows.length?rows.map((r,i)=><tr key={i}>{r.map((v,j)=><td key={j}>{v??"—"}</td>)}</tr>):<tr><td colSpan={heads.length} className="empty">No records</td></tr>}</tbody></table></div>}
function Status({label,value,good}:{label:string,value:any,good?:boolean}){return <div className="statusrow"><span>{label}</span><b className={good?"green":""}>{String(value)}</b></div>}
function Empty({text}:{text:string}){return <div className="emptybox">{text}</div>}
function AccountSettings({api,done,account,path="/account",role="user"}:{api:any,done:()=>void,account:any,path?:string,role?:"user"|"admin"}){const [leverage,setLeverage]=useState(String(account?.leverage??300)),[stop,setStop]=useState(String(account?.stopOutLevel??0)),[call,setCall]=useState(String(account?.marginCallLevel??0)),[name,setName]=useState(String(account?.name??""));const [msg,setMsg]=useState("");useEffect(()=>{setLeverage(String(account?.leverage??300));setStop(String(account?.stopOutLevel??0));setCall(String(account?.marginCallLevel??0));setName(String(account?.name??""));},[account?.leverage,account?.stopOutLevel,account?.marginCallLevel,account?.name]);return <><label>Name<input value={name} onChange={e=>setName(e.target.value)}/></label><label>Leverage<input value={leverage} onChange={e=>setLeverage(e.target.value)}/></label><label>Stop-out level<input value={stop} onChange={e=>setStop(e.target.value)}/></label><label>Margin-call level<input value={call} onChange={e=>setCall(e.target.value)}/></label><button className="primary" onClick={async()=>{try{await api.patch(path,{leverage:Number(leverage),stopOutLevel:stop,marginCallLevel:call,name},role);setMsg("Settings saved.");done();}catch(e){setMsg(String(e));}}}>Save settings</button>{msg&&<small>{msg}</small>}</>}

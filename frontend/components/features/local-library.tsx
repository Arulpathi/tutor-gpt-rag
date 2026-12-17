"use client";

import React, {useRef, useState} from "react";
import {Bookmark, Lock, Trash2, X} from "lucide-react";
import {Button} from "@/components/ui/primitives";

type Entry = {title:string; text:string};
type Vault = {salt:string; iv:string; body:string};
const prefix = "tutor-library-v1:";
const encode = (bytes: Uint8Array) => {
  let raw = "";
  for (let i=0;i<bytes.length;i+=8192) raw += String.fromCharCode(...bytes.subarray(i,i+8192));
  return btoa(raw);
};
const decode = (s:string) => Uint8Array.from(atob(s), ch=>ch.charCodeAt(0));
const random = (length:number) => crypto.getRandomValues(new Uint8Array(length));

async function derive(password:string,salt:string){
  const material=await crypto.subtle.importKey("raw",new TextEncoder().encode(password),"PBKDF2",false,["deriveKey"]);
  return crypto.subtle.deriveKey({name:"PBKDF2",salt:decode(salt),iterations:600000,hash:"SHA-256"},material,{name:"AES-GCM",length:256},false,["encrypt","decrypt"]);
}

export function LocalLibrary({getChat}:{getChat?:()=>Promise<string>}) {
  const dialog=useRef<HTMLDialogElement>(null);
  const [profile,setProfile]=useState("");
  const [password,setPassword]=useState("");
  const [openVault,setOpenVault]=useState<{key:CryptoKey;salt:string;raw:string;entries:Entry[]}|null>(null);
  const [selected,setSelected]=useState<number|null>(null);
  const [busy,setBusy]=useState(false);
  const [error,setError]=useState("");
  const [creating,setCreating]=useState(false);
  const id=prefix+profile.trim().toLowerCase();
  function lock(){setOpenVault(null);setSelected(null);setPassword("");setError("");setCreating(false);}
  async function run(work:()=>Promise<void>){
    setBusy(true);setError("");
    try {await work();} catch {setError("Could not open or save this library. Check your profile, password and available browser storage. If another tab changed it, lock and reopen.");}
    finally {setBusy(false);setPassword("");}
  }
  async function write(key:CryptoKey,salt:string,entries:Entry[],expected:string|null){
    const iv=random(12);
    const bytes=new TextEncoder().encode(JSON.stringify(entries));
    const encrypted=await crypto.subtle.encrypt({name:"AES-GCM",iv,additionalData:new TextEncoder().encode(id)},key,bytes);
    const raw=JSON.stringify({salt,iv:encode(iv),body:encode(new Uint8Array(encrypted))});
    if(localStorage.getItem(id)!==expected) throw new Error();
    localStorage.setItem(id,raw);
    setOpenVault({key,salt,raw,entries});
    setSelected(null);
  }
  async function unlock(){
    const raw=localStorage.getItem(id);
    if(creating){
      if(raw!==null) throw new Error();
      const salt=encode(random(16));
      await write(await derive(password,salt),salt,[],null);
    }else{
      if(!raw) throw new Error();
      const vault:Vault=JSON.parse(raw);
      const key=await derive(password,vault.salt);
      const plain=await crypto.subtle.decrypt({name:"AES-GCM",iv:decode(vault.iv),additionalData:new TextEncoder().encode(id)},key,decode(vault.body));
      setOpenVault({key,salt:vault.salt,raw,entries:JSON.parse(new TextDecoder().decode(plain))});
    }
  }
  return <>
    <Button variant="ghost" size="sm" aria-label="Saved chats" onClick={()=>dialog.current?.showModal()}><Bookmark className="h-4 w-4"/><span className="hidden sm:inline">Saved chats</span></Button>
    <dialog ref={dialog} onCancel={e=>{if(busy)e.preventDefault();}} onClose={lock} aria-label="Saved chats" className="m-auto w-[min(92vw,34rem)] max-h-[85dvh] rounded-2xl bg-[var(--bg-surface)] text-[var(--text-primary)] p-6 shadow-xl">
      <div className="flex items-center justify-between"><h2 className="font-semibold text-lg">Saved chats</h2><Button aria-label="Close saved chats" variant="ghost" disabled={busy} onClick={()=>dialog.current?.close()}><X size={17}/></Button></div>
      <p className="text-xs leading-relaxed my-4 text-[var(--text-secondary)]">Only chats you save are encrypted in this browser. Saved copies survive workspace resets and source deletion. Clearing site data or losing your password makes them unrecoverable. No cloud sync.</p>
      {!openVault ? <form className="grid gap-3" onSubmit={e=>{e.preventDefault();void run(unlock);}}>
        <label className="text-sm">Local profile<input className="mt-1 block w-full border rounded-lg p-2" autoComplete="username" required maxLength={40} disabled={busy} value={profile} onChange={e=>setProfile(e.target.value)}/></label>
        <label className="text-sm">Password<input type="password" autoComplete={creating?"new-password":"current-password"} className="mt-1 block w-full border rounded-lg p-2" required minLength={12} maxLength={256} placeholder="At least 12 characters" disabled={busy} value={password} onChange={e=>setPassword(e.target.value)}/></label>
        <Button type="submit" variant="primary" disabled={busy||!profile.trim()}>{creating?"Create local profile":"Unlock saved chats"}</Button>
        <Button variant="ghost" disabled={busy} onClick={()=>{setCreating(!creating);setError("");setPassword("");}}>{creating?"Use an existing profile":"Create a profile on this device"}</Button>
      </form> : <div className="grid gap-3">
        <div className="flex flex-wrap justify-between gap-2">
          {getChat && <Button variant="primary" disabled={busy} onClick={()=>void run(async()=>{
            const text=await getChat();
            const title=text.split("## You\n\n")[1]?.split("\n")[0].slice(0,70)||"Conversation";
            await write(openVault.key,openVault.salt,[{title,text},...openVault.entries],openVault.raw);
          })}>Save current chat</Button>}
          <Button variant="outline" disabled={busy} onClick={lock}><Lock size={14}/> Lock</Button>
        </div>
        {!openVault.entries.length && <p className="text-sm">Open a conversation and choose Save current chat to keep a copy.</p>}
        {openVault.entries.map((entry,i)=><div key={i} className="flex items-center gap-1">
          <button className="text-sm min-w-0 flex-1 text-left truncate p-2 rounded-lg bg-[var(--bg-muted)]" onClick={()=>setSelected(i===selected?null:i)}>{entry.title}</button>
          <Button variant="ghost" aria-label="Delete saved copy" disabled={busy} onClick={()=>{if(window.confirm("Permanently delete this saved copy?")) void run(()=>write(openVault.key,openVault.salt,openVault.entries.filter((_,j)=>i!==j),openVault.raw));}}><Trash2 size={15}/></Button>
        </div>)}
        {selected!==null && <pre className="whitespace-pre-wrap break-words font-sans text-sm leading-relaxed">{openVault.entries[selected]?.text}</pre>}
        <Button size="sm" variant="ghost" disabled={busy} onClick={()=>{if(window.confirm("Delete this local profile and every saved chat in it?") && localStorage.getItem(id)===openVault.raw){localStorage.removeItem(id);lock();}}}>Delete local profile</Button>
      </div>}
      {error && <p role="alert" className="mt-3 text-sm text-red-500">{error}</p>}
    </dialog>
  </>;
}

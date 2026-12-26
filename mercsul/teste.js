// npm i solc@0.8.28 ganache ethers && node teste.js
const fs=require('fs'),path=require('path'),solc=require('solc'),ganache=require('ganache'),{ethers}=require('ethers');
const src=fs.readFileSync(path.join(__dirname,'MercsulDemo.sol'),'utf8');
const out=JSON.parse(solc.compile(JSON.stringify({language:'Solidity',sources:{'a.sol':{content:src}},settings:{evmVersion:'shanghai',optimizer:{enabled:true},outputSelection:{'*':{'*':['abi','evm.bytecode']}}}})));
for(const e of out.errors||[])console.log(e.formattedMessage);
const C=out.contracts['a.sol'].MercsulDemo,E=ethers.parseEther;let falhas=0;
const ok=(n,c)=>{console.log(c?'ok   ':'FALHA',n);if(!c)falhas++};
const recusa=async(n,f,erro)=>{try{await f();ok(n,false)}catch(e){const d=e.data?.result||e.data||e.info?.error?.data?.result||e.info?.error?.data;const nome=typeof d==='string'?new ethers.Interface(C.abi).parseError(d)?.name:undefined;ok(n+' ['+(nome||e.shortMessage)+']',nome===erro)}};
async function rede(id){const g=ganache.provider({chain:{chainId:id,hardfork:'shanghai'},logging:{quiet:true}});const p=new ethers.BrowserProvider(g,undefined,{cacheTimeout:-1});return [await p.getSigner(0),await p.getSigner(1),await p.getSigner(2)]}
(async()=>{
 const [a,b,c]=await rede(31337);const F=new ethers.ContractFactory(C.abi,C.evm.bytecode.object,a);
 const t=await F.deploy(E('0.8'));await t.waitForDeployment();const go=async x=>(await x).wait();
 const [r]=await rede(1);await recusa('nao nasce na rede principal',()=>new ethers.ContractFactory(C.abi,C.evm.bytecode.object,r).deploy(E('1')),'SoRedeDeTeste');
 await recusa('nao emite sem lastro',()=>t.emitir.staticCall(b.address,1),'SemLastro');
 await go(t.declararReserva(E('800')));await go(t.emitir(b.address,E('1000')));
 ok('emite ate 100% do lastro',await t.balanceOf(b.address)===E('1000')&&await t.coberturaBps()===10000n);
 await recusa('nao passa do lastro',()=>t.emitir.staticCall(b.address,1),'SemLastro');
 await recusa('estranho nao emite',()=>t.connect(b).emitir.staticCall(b.address,1),'SoAdministrador');
 await go(t.connect(b).transfer(c.address,E('10')));ok('transfere',await t.balanceOf(c.address)===E('10'));
 await recusa('sem saldo',()=>t.connect(c).transfer.staticCall(b.address,E('11')),'SaldoInsuficiente');
 await recusa('sem autorizacao',()=>t.connect(c).transferFrom.staticCall(b.address,c.address,1),'SemAutorizacao');
 await go(t.connect(b).approve(c.address,5));await go(t.connect(c).transferFrom(b.address,c.address,5));ok('autorizacao e gasta',await t.allowance(b.address,c.address)===0n);
 await recusa('cotacao absurda',()=>t.publicarCotacao.staticCall(E('8')),'CotacaoInvalida');
 await go(t.publicarCotacao(E('0.9')));ok('cobertura cai se a cesta sobe',await t.coberturaBps()===8888n);
 await go(t.pausar(true));await recusa('pausa',()=>t.connect(b).transfer.staticCall(c.address,1),'Pausado');
 await go(t.connect(b).queimar(E('990')-5n));ok('queima mesmo pausado',await t.totalSupply()===E('10')+5n);
 console.log(falhas?falhas+' falhas':'tudo certo');process.exit(falhas?1:0)})();

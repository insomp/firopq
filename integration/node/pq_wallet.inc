// Included inside pqnode's anonymous namespace; only native wallet builds.
namespace pw=pq::wallet;
constexpr unsigned MAX_SCAN=4096;
struct Current {
    pc::State state;
    std::optional<COutPoint> carrier;
    std::vector<pq::Coin> notes;
};
Current current_pool(){
    AssertLockHeld(cs_main);
    need(chainActive.Height()<=10000,"regtest scan height cap");
    Current out;
    for(int height=1;height<=chainActive.Height();++height){
        CBlock b;need(ReadBlockFromDisk(b,chainActive[height],Params().GetConsensus()),"read active block");
        for(auto& ptr:b.vtx){const auto& tx=*ptr;if(!typed(tx))continue;
            auto t=pc::decode(tx.vExtraPayload);
            // Already consensus-validated block: reconstruct public state only.
            need(pc::root(chain(),t.before)==pc::root(chain(),out.state),"carrier history mismatch");
            out.state=t.before;out.state.value=tx.vout[0].nValue;
            std::visit([&](auto& op){
                for(auto& coin:op.coins){out.notes.push_back(coin);out.state.coins.push_back({coin.key,coin.commitment,{1}});}
                using T=std::decay_t<decltype(op)>;
                if constexpr(std::is_same_v<T,pq::SpendPQ>)for(auto& in:op.inputs)need(out.state.tags.insert(in.tag).second,"duplicate historical tag");
            },t.op);
            need(marker_root(tx.vout[0].scriptPubKey)==pc::root(chain(),out.state),"state commitment mismatch");
            out.carrier=COutPoint(tx.GetHash(),0);
        }
    }
    if(out.carrier){const auto& c=pcoinsTip->AccessCoin(*out.carrier);need(!c.IsSpent()&&c.out.nValue==CAmount(out.state.value)&&marker_root(c.out.scriptPubKey)==pc::root(chain(),out.state),"active carrier mismatch");}
    return out;
}
CWallet* rpc_wallet(const JSONRPCRequest& r){
    if(!enabled())throw JSONRPCError(RPC_INVALID_REQUEST,"PQ wallet is isolated regtest only");
    auto* w=GetWalletForJSONRPCRequest(r);if(!w)throw JSONRPCError(RPC_WALLET_ERROR,"wallet not loaded");
    EnsureWalletIsUnlocked(w);return w;
}
pw::Wallet pqwallet(CWallet& w){
    // Use actual mnemonic seed, not an exposed secp256k1 private key/xpub.
    MnemonicContainer mc=w.GetMnemonicContainer();
    need(!mc.IsNull(),"mnemonic wallet required");
    if(mc.IsCrypted())need(w.DecryptMnemonicContainer(mc),"mnemonic decryption");
    const auto material=mc.GetSeed();need(material.size()>=32,"mnemonic seed unavailable");
    static const unsigned char domain[]="FiroPQ/regtest/wallet-root/v1";
    pw::Root root{};CSHA256().Write(domain,sizeof(domain)-1).Write(material.data(),material.size()).Finalize(root.data());
    pw::Wallet result(root,chain(),suite());memory_cleanse(root.data(),root.size());return result;
}
uint64_t reserve_invoice(CWallet& w){
    AssertLockHeld(w.cs_wallet);need(w.nPQInvoiceNext<MAX_SCAN,"invoice index cap");
    auto i=w.nPQInvoiceNext;
    // Dedicated persisted counter; independent of transaction order/rescan.
    // Write the increment before returning an address.
    need(CWalletDB(w.strWalletFile).WritePQInvoiceNext(i+1),"persist invoice reservation");
    w.nPQInvoiceNext=i+1;return uint64_t(i);
}
uint64_t atomic(const UniValue& v){
    auto a=v.isStr()?v.get_str():v.getValStr();need(!a.empty()&&a.find_first_not_of("0123456789")==a.npos,"use integer atomic units");
    auto n=std::stoull(a);need(n<=pq::MAX_AMOUNT,"amount range");return n;
}
uint64_t index_param(const UniValue& v){auto n=atomic(v);need(n<MAX_SCAN,"index bound");return n;}
UniValue array_arg(const UniValue& a){UniValue v;if(a.isStr())need(v.read(a.get_str()),"JSON array");else v=a;need(v.isArray(),"array");return v;}
pq::Seed raw_seed(const UniValue& a){auto b=ParseHexV(a,"seed");need(b.size()==32,"seed length");pq::Seed s{};std::copy(b.begin(),b.end(),s.begin());return s;}
std::vector<pw::Recipient> recipients(const UniValue& arg){
    auto a=array_arg(arg);need(a.size()<=pq::MAX_ITEMS,"recipient count");std::vector<pw::Recipient> r;
    for(size_t i=0;i<a.size();++i)r.push_back({pw::decode_address(ParseHexV(find_value(a[i],"address"),"invoice address")),atomic(find_value(a[i],"amount"))});return r;
}
std::vector<pq::Payment> exits(const UniValue& arg){
    auto a=array_arg(arg);need(a.size()<=pq::MAX_ITEMS,"exit count");std::vector<pq::Payment> v;
    for(size_t i=0;i<a.size();++i){CBitcoinAddress addr(find_value(a[i],"address").get_str());need(addr.IsValid(),"transparent address");
        auto s=GetScriptForDestination(addr.Get());need(ordinary_exit(s),"P2PKH exit only");
        v.push_back({atomic(find_value(a[i],"amount")),pq::Bytes(s.begin(),s.end())});}return v;
}
std::vector<pw::Received> scan_wallet(const pw::Wallet& w,const Current& p,unsigned n){
    need(n<=MAX_SCAN,"scan cap");std::vector<pw::Issued> book;book.reserve(n);
    for(unsigned i=0;i<n;++i)book.push_back(w.address(i));
    auto out=pw::scan_view(suite(),w.view(),book,p.notes);for(auto& coin:p.notes)if(auto r=w.scan_stealth(coin))out.push_back(std::move(*r));return out;
}
UniValue submit(const JSONRPCRequest& request,CMutableTransaction& tx,bool sign){
    auto raw=EncodeHexTx(CTransaction(tx));JSONRPCRequest q=request;q.fHelp=false;
    if(sign){q.strMethod="signrawtransaction";q.params=UniValue(UniValue::VARR);q.params.push_back(raw);
        auto result=tableRPC.execute(q);need(find_value(result,"complete").get_bool(),"transparent wallet signature failed");raw=find_value(result,"hex").get_str();}
    q.strMethod="sendrawtransaction";q.params=UniValue(UniValue::VARR);q.params.push_back(raw);return tableRPC.execute(q);
}
UniValue getpqstealthaddress(const JSONRPCRequest& r){
    if(r.fHelp||r.params.size()!=0)throw std::runtime_error("getpqstealthaddress (offline reusable experimental address)");
    try{auto* w=rpc_wallet(r);LOCK2(cs_main,w->cs_wallet);return HexStr(pw::encode_address(pqwallet(*w).stealth_address()));}
    catch(const std::exception& e){throw JSONRPCError(RPC_WALLET_ERROR,e.what());}
}
UniValue getpqcontact(const JSONRPCRequest& r){
    if(r.fHelp||r.params.size()!=0)throw std::runtime_error("getpqcontact (interactive reusable address; regtest only)");
    try{auto* w=rpc_wallet(r);LOCK2(cs_main,w->cs_wallet);return HexStr(pw::encode_contact(pqwallet(*w).contact()));}
    catch(const std::exception& e){throw JSONRPCError(RPC_WALLET_ERROR,e.what());}
}
UniValue getpqaddress(const JSONRPCRequest& r){
    if(r.fHelp||r.params.size()>1)throw std::runtime_error("getpqaddress ( recovery_index ) (new one-time invoice if omitted; do not reuse recovered invoice)");
    try{auto* w=rpc_wallet(r);LOCK2(cs_main,w->cs_wallet);auto wallet=pqwallet(*w);uint64_t i=r.params.size()?index_param(r.params[0]):reserve_invoice(*w);
        if(r.params.size())need(i<uint64_t(w->nPQInvoiceNext),"unreserved recovery index");
        UniValue out(UniValue::VOBJ);out.pushKV("index",int64_t(i));out.pushKV("address",HexStr(pw::encode_address(wallet.address(i).address)));return out;}
    catch(const std::exception& e){throw JSONRPCError(RPC_WALLET_ERROR,e.what());}
}
UniValue pqrestoreindex(const JSONRPCRequest& r){
    if(r.fHelp||r.params.size()!=1)throw std::runtime_error("pqrestoreindex next_index (monotonic invoice high-water mark after seed restore)");
    try{auto* w=rpc_wallet(r);LOCK2(cs_main,w->cs_wallet);auto n=atomic(r.params[0]);
        need(n>=w->nPQInvoiceNext&&n<=MAX_SCAN,"invoice high-water mark must not decrease");
        need(CWalletDB(w->strWalletFile).WritePQInvoiceNext(n),"persist invoice high-water mark");
        w->nPQInvoiceNext=n;return int64_t(n);
    }catch(const std::exception& e){throw JSONRPCError(RPC_WALLET_ERROR,e.what());}
}
UniValue pqrequestinvoice(const JSONRPCRequest& r){
    if(r.fHelp||r.params.size()!=2)throw std::runtime_error("pqrequestinvoice contact amount_atomic (keep returned ticket private)");
    if(!enabled())throw JSONRPCError(RPC_INVALID_REQUEST,"regtest only");
    try{auto c=pw::decode_contact(ParseHexV(r.params[0],"contact"));need(c.chain==chain()&&c.suite==suite().seed(),"wrong contact network");
        auto a=pw::request_invoice(c,atomic(r.params[1]));UniValue o(UniValue::VOBJ);o.pushKV("request",HexStr(a.wire));o.pushKV("reply_key",HexStr(a.response_key));
        o.pushKV("amount",int64_t(a.amount));memory_cleanse(a.response_key.data(),a.response_key.size());return o;}
    catch(const std::exception& e){throw JSONRPCError(RPC_INVALID_PARAMETER,e.what());}
}
UniValue pqreplyinvoice(const JSONRPCRequest& r){
    if(r.fHelp||r.params.size()!=1)throw std::runtime_error("pqreplyinvoice requesthex (reserve and encrypt one-time invoice)");
    try{auto* w=rpc_wallet(r);LOCK2(cs_main,w->cs_wallet);auto wallet=pqwallet(*w);auto i=reserve_invoice(*w);
        UniValue o(UniValue::VOBJ);o.pushKV("index",int64_t(i));o.pushKV("response",HexStr(wallet.issue_invoice(ParseHexV(r.params[0],"request"),i)));return o;}
    catch(const std::exception& e){throw JSONRPCError(RPC_WALLET_ERROR,e.what());}
}
UniValue pqacceptinvoice(const JSONRPCRequest& r){
    if(r.fHelp||r.params.size()!=4)throw std::runtime_error("pqacceptinvoice requesthex replykey amount_atomic responsehex");
    if(!enabled())throw JSONRPCError(RPC_INVALID_REQUEST,"regtest only");
    try{pw::Request a{ParseHexV(r.params[0],"request"),raw_seed(r.params[1]),atomic(r.params[2]),chain(),suite().seed()};
        auto out=HexStr(pw::encode_address(pw::accept_invoice(a,ParseHexV(r.params[3],"response"))));memory_cleanse(a.response_key.data(),a.response_key.size());return out;}
    catch(const std::exception& e){throw JSONRPCError(RPC_INVALID_PARAMETER,e.what());}
}
UniValue getpqviewkey(const JSONRPCRequest& r){
    if(r.fHelp||r.params.size()!=0)throw std::runtime_error("getpqviewkey (exports privacy-sensitive viewing root and public invoice book, NOT spend keys)");
    try{auto* w=rpc_wallet(r);LOCK2(cs_main,w->cs_wallet);auto wallet=pqwallet(*w);auto v=wallet.view();
        need(w->nPQInvoiceNext<=MAX_SCAN,"view book limit");
        UniValue out(UniValue::VOBJ),book(UniValue::VARR);out.pushKV("view_root",HexStr(v.root));out.pushKV("chain",HexStr(v.chain));out.pushKV("suite",HexStr(v.suite));
        for(uint64_t i=0;i<uint64_t(w->nPQInvoiceNext);++i){UniValue a(UniValue::VOBJ);a.pushKV("index",int64_t(i));a.pushKV("address",HexStr(pw::encode_address(wallet.address(i).address)));book.push_back(a);}
        out.pushKV("book",book);out.pushKV("stealth_address",HexStr(pw::encode_address(wallet.stealth_address())));memory_cleanse(v.root.data(),v.root.size());return out;}
    catch(const std::exception& e){throw JSONRPCError(RPC_WALLET_ERROR,e.what());}
}
UniValue getpqpool(const JSONRPCRequest& r){
    if(r.fHelp||r.params.size()!=0)throw std::runtime_error("getpqpool (confirmed carrier state; regtest only)");
    if(!enabled())throw JSONRPCError(RPC_INVALID_REQUEST,"regtest only");
    try{LOCK(cs_main);auto p=current_pool();UniValue o(UniValue::VOBJ);o.pushKV("pool_atomic",int64_t(p.state.value));o.pushKV("coins",int(p.state.coins.size()));o.pushKV("tags",int(p.state.tags.size()));
        if(p.carrier){o.pushKV("txid",p.carrier->hash.GetHex());o.pushKV("vout",int(p.carrier->n));}return o;}
    catch(const std::exception& e){throw JSONRPCError(RPC_MISC_ERROR,e.what());}
}
UniValue listpqcoins(const JSONRPCRequest& r){
    if(r.fHelp||r.params.size()>1)throw std::runtime_error("listpqcoins ( scan_count ) (confirmed owned notes; unlocked mnemonic wallet)");
    try{auto* w=rpc_wallet(r);LOCK2(cs_main,w->cs_wallet);auto wallet=pqwallet(*w);auto p=current_pool();
        auto count=r.params.size()?atomic(r.params[0]):uint64_t(w->nPQInvoiceNext);need(count<=MAX_SCAN,"scan limit");
        UniValue out(UniValue::VARR);for(auto& coin:scan_wallet(wallet,p,unsigned(count))){auto own=wallet.recover(coin);
            UniValue a(UniValue::VOBJ);if(coin.index==pw::STEALTH_INDEX){pq::Bytes key;for(auto x:coin.coin.key){key.push_back(uint8_t(x));key.push_back(uint8_t(x>>8));}a.pushKV("coin_key",HexStr(key));}else a.pushKV("index",int64_t(coin.index));a.pushKV("amount_atomic",int64_t(coin.opening.amount));
            a.pushKV("spent",p.state.tags.contains(suite().tag(own.secret)));out.push_back(a);}return out;}
    catch(const std::exception& e){throw JSONRPCError(RPC_WALLET_ERROR,e.what());}
}
UniValue getpqbalance(const JSONRPCRequest& r){
    if(r.fHelp||r.params.size()>1)throw std::runtime_error("getpqbalance ( scan_count )");
    auto coins=listpqcoins(r);uint64_t sum=0;for(size_t i=0;i<coins.size();++i)if(!find_value(coins[i],"spent").get_bool()){auto n=atomic(find_value(coins[i],"amount_atomic"));need(n<=pq::MAX_AMOUNT-sum,"balance");sum+=n;}
    UniValue out(UniValue::VOBJ);out.pushKV("balance_atomic",int64_t(sum));return out;
}
UniValue mintpq(const JSONRPCRequest& r){
    if(r.fHelp||r.params.size()!=3)throw std::runtime_error("mintpq funding_outpoints_json recipients_json fee_atomic (exact funding; auto-add confirmed carrier)");
    try{auto* w=rpc_wallet(r);CMutableTransaction m;
        {LOCK2(cs_main,w->cs_wallet);auto p=current_pool();m.nVersion=3;m.nType=TRANSACTION_MINT_PQ;
        m.vin=inputs(array_arg(r.params[0]));if(p.carrier)m.vin.insert(m.vin.begin(),CTxIn(*p.carrier));auto h=host(m.vin,*pcoinsTip);
        auto rs=recipients(r.params[1]);auto fee=atomic(r.params[2]);need(h.ctx.funding>fee&&!rs.empty(),"mint value");
        pq::MintPQ t{pc::funding(h.ctx),fee,{},{}};std::vector<pq::Opening> openings;uint64_t total=fee;
        for(auto& a:rs){need(a.amount>0&&a.amount<=h.ctx.funding-total,"mint sum");total+=a.amount;auto note=pw::pay(suite(),chain(),a.address,a.amount);t.coins.push_back(std::move(note.coin));openings.push_back(std::move(note.opening));}
        need(total==h.ctx.funding,"funding must equal outputs plus fee");pc::Transition z{p.state,t};auto rnd=pw::new_root();
        t.value_proof=suite().prove_values({},t.coins,h.ctx.funding,fee,openings,pc::message(h.ctx,z),rnd);memory_cleanse(rnd.data(),rnd.size());z.op=t;
        m.vExtraPayload=pc::encode(z);m.vout=outputs(z,transition(z,h));}
        return submit(r,m,true);
    }catch(const std::exception& e){throw JSONRPCError(RPC_WALLET_ERROR,e.what());}
}
UniValue spendpq(const JSONRPCRequest& r){
    if(r.fHelp||r.params.size()!=4)throw std::runtime_error("spendpq owned_index_or_coin_key recipients_json transparent_exits_json fee_atomic (one input, exact amount)");
    try{auto* w=rpc_wallet(r);CMutableTransaction m;
        {LOCK2(cs_main,w->cs_wallet);auto p=current_pool();need(bool(p.carrier)&&p.state.coins.size()>=64,"pool not ready");
        auto wallet=pqwallet(*w);std::optional<pw::Received> selected;
        auto selector=r.params[0].isStr()?r.params[0].get_str():r.params[0].getValStr();
        if(selector.size()==512){auto bytes=ParseHexV(r.params[0],"coin key");pq::Coeffs key;for(size_t j=0;j<bytes.size();j+=2)key.push_back(uint16_t(bytes[j])|(uint16_t(bytes[j+1])<<8));for(auto& c:p.notes)if(c.key==key)selected=wallet.scan_stealth(c);}
        else{auto index=index_param(r.params[0]);for(auto& c:p.notes)if(auto a=wallet.scan(c,index)){need(!selected,"duplicate owned note");selected=std::move(a);}}
        need(bool(selected),"owned coin not found");auto own=wallet.recover(*selected);auto tag=suite().tag(own.secret);need(!p.state.tags.contains(tag),"coin spent");
        auto i=std::find_if(p.state.coins.begin(),p.state.coins.end(),[&](auto& c){return c.key==own.coin.key&&c.commitment==own.coin.commitment;});need(i!=p.state.coins.end(),"coin not in pool");
        auto pos=size_t(i-p.state.coins.begin());pq::SpendPQ t;t.anchor=pc::root(chain(),p.state);t.fee=atomic(r.params[3]);t.cover_start=std::min(pos,p.state.coins.size()-64);t.cover_count=64;t.exits=exits(r.params[2]);
        auto rng=pw::new_root();auto refreshed=suite().blind(own.opening.amount,rng);memory_cleanse(rng.data(),rng.size());t.inputs={{tag,suite().commit(refreshed),{}}};
        uint64_t total=t.fee;need(total<=own.opening.amount,"fee");for(auto& e:t.exits){need(e.amount>0&&e.amount<=own.opening.amount-total,"exit sum");total+=e.amount;}
        auto public_out=total;std::vector<pq::Opening> openings{refreshed};
        for(auto& a:recipients(r.params[1])){need(a.amount>0&&a.amount<=own.opening.amount-total,"payment sum");total+=a.amount;auto note=pw::pay(suite(),chain(),a.address,a.amount);t.coins.push_back(std::move(note.coin));openings.push_back(std::move(note.opening));}
        need(total==own.opening.amount&&(!t.coins.empty()||!t.exits.empty()),"spend balance");
        m.nVersion=3;m.nType=TRANSACTION_SPEND_PQ;m.vin.emplace_back(*p.carrier);auto h=host(m.vin,*pcoinsTip);
        pc::Transition z{p.state,t};auto msg=pc::message(h.ctx,z);std::vector<pq::Coin> ring(p.state.coins.begin()+t.cover_start,p.state.coins.begin()+t.cover_start+64);
        rng=pw::new_root();t.inputs[0].proof=suite().sign_member(ring,{pos-t.cover_start,own,refreshed},t.inputs[0],msg,rng);memory_cleanse(rng.data(),rng.size());
        rng=pw::new_root();t.value_proof=suite().prove_values({t.inputs[0].refreshed},t.coins,0,public_out,openings,msg,rng);memory_cleanse(rng.data(),rng.size());
        z.op=t;m.vExtraPayload=pc::encode(z);m.vout=outputs(z,transition(z,h));}
        return submit(r,m,false);
    }catch(const std::exception& e){throw JSONRPCError(RPC_WALLET_ERROR,e.what());}
}

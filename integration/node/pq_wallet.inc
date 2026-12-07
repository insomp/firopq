// Included inside pqnode's anonymous namespace; only native wallet builds.
namespace pw=pq::wallet;
// No preissued addresses or invoice counter; scan all bounded confirmed notes.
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
            auto t=pc::decode(tx.vExtraPayload);need(t.version==2,"offline history version");
            // Already consensus-validated block: reconstruct public state only.
            need(pc::root(chain(),t.before,2)==pc::root(chain(),out.state,2),"carrier history mismatch");
            out.state=t.before;out.state.value=tx.vout[0].nValue;
            std::visit([&](auto& op){
                for(auto& coin:op.coins){out.notes.push_back(coin);out.state.coins.push_back({coin.key,coin.commitment,{1}});}
                using T=std::decay_t<decltype(op)>;
                if constexpr(std::is_same_v<T,pq::SpendPQ>)for(auto& in:op.inputs)need(out.state.tags.insert(in.tag).second,"duplicate historical tag");
            },t.op);
            need(marker_root(tx.vout[0].scriptPubKey)==pc::root(chain(),out.state,2),"state commitment mismatch");
            out.carrier=COutPoint(tx.GetHash(),0);
        }
    }
    if(out.carrier){const auto& c=pcoinsTip->AccessCoin(*out.carrier);need(!c.IsSpent()&&c.out.nValue==CAmount(out.state.value)&&marker_root(c.out.scriptPubKey)==pc::root(chain(),out.state,2),"active carrier mismatch");}
    return out;
}
CWallet* rpc_wallet(const JSONRPCRequest& r){
    if(!enabled())throw JSONRPCError(RPC_INVALID_REQUEST,"PQ wallet is isolated regtest only");
    auto* w=GetWalletForJSONRPCRequest(r);if(!w)throw JSONRPCError(RPC_WALLET_ERROR,"wallet not loaded");
    EnsureWalletIsUnlocked(w);return w;
}
pw::OfflineWallet pqwallet(CWallet& w){
    // Use actual mnemonic seed, not an exposed secp256k1 private key/xpub.
    MnemonicContainer mc=w.GetMnemonicContainer();
    need(!mc.IsNull(),"mnemonic wallet required");
    if(mc.IsCrypted())need(w.DecryptMnemonicContainer(mc),"mnemonic decryption");
    const auto material=mc.GetSeed();need(material.size()>=32,"mnemonic seed unavailable");
    static const unsigned char domain[]="FiroPQ/regtest/offline-wallet-root/v2";
    pw::Root root{};CSHA256().Write(domain,sizeof(domain)-1).Write(material.data(),material.size()).Finalize(root.data());
    pw::OfflineWallet result(root,chain(),suite());memory_cleanse(root.data(),root.size());return result;
}
uint64_t atomic(const UniValue& v){
    auto a=v.isStr()?v.get_str():v.getValStr();need(!a.empty()&&a.find_first_not_of("0123456789")==a.npos,"use integer atomic units");
    auto n=std::stoull(a);need(n<=pq::MAX_AMOUNT,"amount range");return n;
}
UniValue array_arg(const UniValue& a){UniValue v;if(a.isStr())need(v.read(a.get_str()),"JSON array");else v=a;need(v.isArray(),"array");return v;}
pq::Seed raw_seed(const UniValue& a){auto b=ParseHexV(a,"seed");need(b.size()==32,"seed length");pq::Seed s{};std::copy(b.begin(),b.end(),s.begin());return s;}
struct OfflineRecipient {pw::OfflineAddress address;pq::Amount amount;};
std::vector<OfflineRecipient> recipients(const UniValue& arg){
    auto a=array_arg(arg);need(a.size()<=pq::MAX_ITEMS,"recipient count");std::vector<OfflineRecipient> r;
    for(size_t i=0;i<a.size();++i)r.push_back({pw::decode_offline_address(ParseHexV(find_value(a[i],"address"),"offline address")),atomic(find_value(a[i],"amount"))});return r;
}
std::vector<pq::Payment> exits(const UniValue& arg){
    auto a=array_arg(arg);need(a.size()<=pq::MAX_ITEMS,"exit count");std::vector<pq::Payment> v;
    for(size_t i=0;i<a.size();++i){CBitcoinAddress addr(find_value(a[i],"address").get_str());need(addr.IsValid(),"transparent address");
        auto s=GetScriptForDestination(addr.Get());need(ordinary_exit(s),"P2PKH exit only");
        v.push_back({atomic(find_value(a[i],"amount")),pq::Bytes(s.begin(),s.end())});}return v;
}
std::string coin_key(const pq::Coeffs& key){pq::Bytes b;for(auto v:key){b.push_back(uint8_t(v));b.push_back(uint8_t(v>>8));}return HexStr(b);}
pq::Coeffs read_coin_key(const UniValue& value){auto b=ParseHexV(value,"coin key");need(b.size()==4*bloom::D,"coin key length");pq::Coeffs out;for(size_t i=0;i<b.size();i+=2){auto x=uint16_t(unsigned(b[i])|(unsigned(b[i+1])<<8));need(x<bloom::P,"coin key residue");out.push_back(x);}return out;}
UniValue submit(const JSONRPCRequest& request,CMutableTransaction& tx,bool sign){
    auto raw=EncodeHexTx(CTransaction(tx));JSONRPCRequest q=request;q.fHelp=false;
    if(sign){q.strMethod="signrawtransaction";q.params=UniValue(UniValue::VARR);q.params.push_back(raw);
        auto result=tableRPC.execute(q);need(find_value(result,"complete").get_bool(),"transparent wallet signature failed");raw=find_value(result,"hex").get_str();}
    q.strMethod="sendrawtransaction";q.params=UniValue(UniValue::VARR);q.params.push_back(raw);return tableRPC.execute(q);
}
UniValue getpqaddress(const JSONRPCRequest& r){
    if(r.fHelp||r.params.size()!=0)throw std::runtime_error("getpqaddress (reusable offline PQ address, experimental regtest)");
    try{auto* w=rpc_wallet(r);LOCK2(cs_main,w->cs_wallet);return HexStr(pw::encode_offline_address(pqwallet(*w).address()));}
    catch(const std::exception& e){throw JSONRPCError(RPC_WALLET_ERROR,e.what());}
}
UniValue getpqviewkey(const JSONRPCRequest& r){
    if(r.fHelp||r.params.size()!=0)throw std::runtime_error("getpqviewkey (privacy-sensitive incoming viewing root, no spending authority)");
    try{auto* w=rpc_wallet(r);LOCK2(cs_main,w->cs_wallet);auto v=pqwallet(*w).view();UniValue o(UniValue::VOBJ);
        o.pushKV("address",HexStr(pw::encode_offline_address(v.address)));o.pushKV("view_root",HexStr(v.root));memory_cleanse(v.root.data(),v.root.size());return o;}
    catch(const std::exception& e){throw JSONRPCError(RPC_WALLET_ERROR,e.what());}
}
UniValue scanpqview(const JSONRPCRequest& r){
    if(r.fHelp||r.params.size()!=2)throw std::runtime_error("scanpqview address view_root (incoming notes only, no spent status)");
    if(!enabled())throw JSONRPCError(RPC_INVALID_REQUEST,"regtest only");
    try{auto address=pw::decode_offline_address(ParseHexV(r.params[0],"address"));need(address.chain==chain()&&address.suite==suite().seed(),"view domain");
        pw::OfflineView v{raw_seed(r.params[1]),std::move(address)};LOCK(cs_main);auto p=current_pool();UniValue out(UniValue::VARR);
        for(auto& c:p.notes)if(auto a=pw::scan_offline(suite(),v,c)){UniValue row(UniValue::VOBJ);row.pushKV("key",coin_key(c.key));row.pushKV("amount_atomic",int64_t(a->opening.amount));out.push_back(row);}
        memory_cleanse(v.root.data(),v.root.size());return out;}
    catch(const std::exception& e){throw JSONRPCError(RPC_INVALID_PARAMETER,e.what());}
}
UniValue getpqpool(const JSONRPCRequest& r){
    if(r.fHelp||r.params.size()!=0)throw std::runtime_error("getpqpool (confirmed carrier state; regtest only)");
    if(!enabled())throw JSONRPCError(RPC_INVALID_REQUEST,"regtest only");
    try{LOCK(cs_main);auto p=current_pool();UniValue o(UniValue::VOBJ);o.pushKV("pool_atomic",int64_t(p.state.value));o.pushKV("coins",int(p.state.coins.size()));o.pushKV("tags",int(p.state.tags.size()));
        if(p.carrier){o.pushKV("txid",p.carrier->hash.GetHex());o.pushKV("vout",int(p.carrier->n));}return o;}
    catch(const std::exception& e){throw JSONRPCError(RPC_MISC_ERROR,e.what());}
}
UniValue listpqcoins(const JSONRPCRequest& r){
    if(r.fHelp||r.params.size()!=0)throw std::runtime_error("listpqcoins (confirmed owned notes; unlocked mnemonic wallet)");
    try{auto* w=rpc_wallet(r);LOCK2(cs_main,w->cs_wallet);auto wallet=pqwallet(*w);auto p=current_pool();UniValue out(UniValue::VARR);
        for(auto& c:p.notes)if(auto own=wallet.recover(c)){UniValue a(UniValue::VOBJ);a.pushKV("key",coin_key(c.key));a.pushKV("amount_atomic",int64_t(own->opening.amount));
            a.pushKV("spent",UniValue(p.state.tags.contains(suite().tag(own->secret))));memory_cleanse(own->secret.s.data(),own->secret.s.size());out.push_back(a);}return out;}
    catch(const std::exception& e){throw JSONRPCError(RPC_WALLET_ERROR,e.what());}
}
UniValue getpqbalance(const JSONRPCRequest& r){
    if(r.fHelp||r.params.size()!=0)throw std::runtime_error("getpqbalance");
    auto coins=listpqcoins(r);uint64_t sum=0;for(size_t i=0;i<coins.size();++i)if(!find_value(coins[i],"spent").get_bool()){auto n=atomic(find_value(coins[i],"amount_atomic"));need(n<=pq::MAX_AMOUNT-sum,"balance");sum+=n;}
    UniValue out(UniValue::VOBJ);out.pushKV("balance_atomic",int64_t(sum));return out;
}
UniValue mintpq(const JSONRPCRequest& r){
    if(r.fHelp||r.params.size()!=3)throw std::runtime_error("mintpq funding_outpoints_json recipients_json fee_atomic (exact funding; auto-add confirmed carrier)");
    try{auto* w=rpc_wallet(r);CMutableTransaction m;
        {LOCK2(cs_main,w->cs_wallet);auto p=current_pool();m.nVersion=3;m.nType=TRANSACTION_MINT_PQ_OFFLINE;
        m.vin=inputs(array_arg(r.params[0]));if(p.carrier)m.vin.insert(m.vin.begin(),CTxIn(*p.carrier));auto h=host(m.vin,*pcoinsTip);
        auto rs=recipients(r.params[1]);auto fee=atomic(r.params[2]);need(h.ctx.funding>fee&&!rs.empty(),"mint value");
        pq::MintPQ t{pc::funding(h.ctx,2),fee,{},{}};std::vector<pq::Opening> openings;uint64_t total=fee;
        for(auto& a:rs){need(a.amount>0&&a.amount<=h.ctx.funding-total,"mint sum");total+=a.amount;auto note=pw::pay_offline(suite(),chain(),a.address,a.amount);t.coins.push_back(std::move(note.coin));openings.push_back(std::move(note.opening));}
        need(total==h.ctx.funding,"funding must equal outputs plus fee");pc::Transition z{p.state,t,2};auto rnd=pw::new_root();
        t.value_proof=suite().values().prove_values({},t.coins,h.ctx.funding,fee,openings,pc::message(h.ctx,z),rnd);memory_cleanse(rnd.data(),rnd.size());z.op=t;
        m.vExtraPayload=pc::encode(z);m.vout=outputs(z,transition(z,h));}
        return submit(r,m,true);
    }catch(const std::exception& e){throw JSONRPCError(RPC_WALLET_ERROR,e.what());}
}
UniValue spendpq(const JSONRPCRequest& r){
    if(r.fHelp||r.params.size()!=4)throw std::runtime_error("spendpq owned_coin_key recipients_json transparent_exits_json fee_atomic (one input, exact amount)");
    try{auto* w=rpc_wallet(r);CMutableTransaction m;
        {LOCK2(cs_main,w->cs_wallet);auto p=current_pool();need(bool(p.carrier)&&p.state.coins.size()>=64,"pool not ready");
        auto wallet=pqwallet(*w);auto wanted=read_coin_key(r.params[0]);std::optional<pq::Owned> selected;
        for(auto& c:p.notes)if(c.key==wanted){selected=wallet.recover(c);break;}
        need(bool(selected),"owned coin not found");auto own=std::move(*selected);auto tag=suite().tag(own.secret);need(!p.state.tags.contains(tag),"coin spent");
        auto i=std::find_if(p.state.coins.begin(),p.state.coins.end(),[&](auto& c){return c.key==own.coin.key&&c.commitment==own.coin.commitment;});need(i!=p.state.coins.end(),"coin not in pool");
        auto pos=size_t(i-p.state.coins.begin());pq::SpendPQ t;t.anchor=pc::root(chain(),p.state,2);t.fee=atomic(r.params[3]);t.cover_start=std::min(pos,p.state.coins.size()-64);t.cover_count=64;t.exits=exits(r.params[2]);
        auto rng=pw::new_root();auto refreshed=suite().values().blind(own.opening.amount,rng);memory_cleanse(rng.data(),rng.size());t.inputs={{tag,suite().values().commit(refreshed),{}}};
        uint64_t total=t.fee;need(total<=own.opening.amount,"fee");for(auto& e:t.exits){need(e.amount>0&&e.amount<=own.opening.amount-total,"exit sum");total+=e.amount;}
        auto public_out=total;std::vector<pq::Opening> openings{refreshed};
        for(auto& a:recipients(r.params[1])){need(a.amount>0&&a.amount<=own.opening.amount-total,"payment sum");total+=a.amount;auto note=pw::pay_offline(suite(),chain(),a.address,a.amount);t.coins.push_back(std::move(note.coin));openings.push_back(std::move(note.opening));}
        need(total==own.opening.amount&&(!t.coins.empty()||!t.exits.empty()),"spend balance");
        m.nVersion=3;m.nType=TRANSACTION_SPEND_PQ_OFFLINE;m.vin.emplace_back(*p.carrier);auto h=host(m.vin,*pcoinsTip);
        pc::Transition z{p.state,t,2};auto msg=pc::message(h.ctx,z);std::vector<pq::Coin> ring(p.state.coins.begin()+t.cover_start,p.state.coins.begin()+t.cover_start+64);
        rng=pw::new_root();t.inputs[0].proof=suite().sign_member(ring,{pos-t.cover_start,own,refreshed},t.inputs[0],msg,rng);memory_cleanse(rng.data(),rng.size());
        rng=pw::new_root();t.value_proof=suite().values().prove_values({t.inputs[0].refreshed},t.coins,0,public_out,openings,msg,rng);memory_cleanse(rng.data(),rng.size());
        memory_cleanse(own.secret.s.data(),own.secret.s.size());z.op=t;m.vExtraPayload=pc::encode(z);m.vout=outputs(z,transition(z,h));}
        return submit(r,m,false);
    }catch(const std::exception& e){throw JSONRPCError(RPC_WALLET_ERROR,e.what());}
}

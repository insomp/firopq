// Fixed-denomination private threshold carrier, isolated to regtest.
namespace th = sparkpq::native_bloom::threshold;
namespace tw = th::wire;
constexpr size_t T3_RECORDS=10, T3_PAYLOAD=1000000;
bool threshold_type(const CTransaction& t) {
    return t.nType==TRANSACTION_MINT_PQ_THRESHOLD || t.nType==TRANSACTION_SPEND_PQ_THRESHOLD;
}
bool threshold_marker(const CScript& s) { return marker_any(s) && s[4]==3; }
const pq::OfflineSuite& threshold_suite() {
    static const pq::OfflineSuite s(tw::setup_seed(chain()));
    return s;
}
struct ThresholdState {
    std::vector<th::FundedCoin> coins;
    std::set<pq::Coeffs> tags;
    CAmount value() const {
        need(tags.size()<=coins.size() && coins.size()<=T3_RECORDS,"threshold state dimensions");
        return CAmount(coins.size()-tags.size())*CAmount(tw::fixed_principal);
    }
};
void t3number(pq::Bytes& out,uint64_t v,unsigned width) {
    for(unsigned i=0;i<width;++i) out.push_back(uint8_t(v>>(8*i)));
}
void t3field(pq::Bytes& out,const pq::Bytes& b) {
    need(b.size()<=T3_PAYLOAD && out.size()+4+b.size()<=T3_PAYLOAD,"threshold payload limit");
    t3number(out,b.size(),4);out.insert(out.end(),b.begin(),b.end());
}
struct ThresholdReader {
    const pq::Bytes& bytes;
    size_t pos{};
    uint64_t number(unsigned width) {
        need(width<=8 && width<=bytes.size()-pos,"truncated threshold integer");
        uint64_t v=0;for(unsigned i=0;i<width;++i)v|=uint64_t(bytes[pos++])<<(8*i);
        return v;
    }
    pq::Bytes field(size_t maximum) {
        const size_t n=number(4);need(n<=maximum && n<=bytes.size()-pos,"threshold field length");
        const auto begin=bytes.begin()+pos;pos+=n;return {begin,begin+n};
    }
};
void t3state(pq::Bytes& out,const ThresholdState& state) {
    state.value();t3number(out,state.coins.size(),1);
    for(const auto& coin:state.coins) t3field(out,tw::encode_coin(coin));
    t3number(out,state.tags.size(),1);
    for(const auto& tag:state.tags) {
        need(tag.size()==2*bloom::D,"threshold tag width");
        for(auto c:tag){need(c<=3,"threshold tag coefficient");t3number(out,c,2);}
    }
}
ThresholdState t3state(ThresholdReader& r) {
    ThresholdState st;
    const size_t coins=r.number(1);need(coins<=T3_RECORDS,"threshold record count");
    for(size_t i=0;i<coins;++i)st.coins.push_back(tw::decode_coin(r.field(8192)));
    const size_t tags=r.number(1);need(tags<=coins,"threshold tag count");
    for(size_t i=0;i<tags;++i) {
        pq::Coeffs tag(2*bloom::D);
        for(auto& c:tag){c=uint16_t(r.number(2));need(c<=3,"threshold tag encoding");}
        need(st.tags.empty() || *st.tags.rbegin()<tag,"threshold tag order");
        st.tags.insert(std::move(tag));
    }
    return st;
}
pq::Seed t3root(const ThresholdState& state) {
    static const char domain[]="FiroPQ/private-2of3/confirmed-state/v1";
    const auto network=chain();pq::Bytes encoded;t3state(encoded,state);pq::Seed root{};
    CSHA256().Write(reinterpret_cast<const unsigned char*>(domain),sizeof(domain)-1)
        .Write(network.data(),network.size()).Write(encoded.data(),encoded.size()).Finalize(root.data());
    return root;
}
CScript t3script(const ThresholdState& st) {
    const auto root=t3root(st);pq::Bytes p{'P','Q','C',3};
    p.insert(p.end(),root.begin(),root.end());return CScript()<<p<<OP_DROP<<OP_TRUE;
}
struct ThresholdTx {
    ThresholdState before;
    pq::Amount fee{};
    std::optional<th::FundedCoin> deposit;
    std::optional<tw::Spend> spend;
    CScript destination;
};
pq::Bytes t3encode(const ThresholdTx& t) {
    need(t.deposit.has_value()!=t.spend.has_value(),"threshold operation");
    pq::Bytes data{'P','Q','T',3};t3state(data,t.before);t3number(data,t.fee,8);
    if(t.deposit)t3field(data,tw::encode_coin(*t.deposit));
    else {
        t3field(data,pq::Bytes(t.destination.begin(),t.destination.end()));
        t3field(data,tw::encode_spend(*t.spend));
    }
    return data;
}
ThresholdTx t3decode(const CTransaction& tx) {
    const auto& b=tx.vExtraPayload;
    need(b.size()>=4 && b.size()<=T3_PAYLOAD && b[0]=='P' && b[1]=='Q' && b[2]=='T' && b[3]==3,"threshold payload");
    ThresholdReader r{b,4};ThresholdTx t;t.before=t3state(r);t.fee=r.number(8);
    if(tx.nType==TRANSACTION_MINT_PQ_THRESHOLD)t.deposit=tw::decode_coin(r.field(8192));
    else {
        need(tx.nType==TRANSACTION_SPEND_PQ_THRESHOLD,"threshold type");
        const auto script=r.field(1024);t.destination=CScript(script.begin(),script.end());
        t.spend=tw::decode_spend(r.field(T3_PAYLOAD));
    }
    need(r.pos==b.size(),"trailing threshold payload");return t;
}
tw::Context t3intent(const ThresholdState& st,const COutPoint& carrier,const CScript& dest,pq::Amount fee) {
    need(ordinary_exit(dest) && fee<tw::fixed_principal,"threshold exit or fee");
    tw::Context c;c.chain=chain();c.previous_root=t3root(st);
    c.prevouts={pq::funding_id(c.chain,seed(carrier.hash),carrier.n)};
    c.principal=tw::fixed_principal;c.fee=fee;c.destination.assign(dest.begin(),dest.end());return c;
}
void t3append(ThresholdState& st,const th::FundedCoin& entry) {
    need(st.coins.size()<T3_RECORDS && entry.coin.note.size()==tw::envelope_bytes &&
         entry.coin.note[0]==3,"threshold note version, size or pool capacity");
    for(const auto& prior:st.coins)need(prior.coin.key!=entry.coin.key,"duplicate threshold ownership key");
    st.coins.push_back(entry);
}
struct ThresholdDuplicate : std::invalid_argument {
    ThresholdDuplicate() : std::invalid_argument("threshold coin already spent") {}
};
std::vector<CTxOut> t3outputs(const CTransaction& tx,ThresholdTx t,const CCoinsViewCache& view) {
    const auto& vin=tx.vin;
    need(tx.nLockTime==0 && !vin.empty() && vin.size()<=2,"threshold input count/locktime");
    for(const auto& input:vin)need(input.nSequence==0xffffffffu,"threshold sequence");
    const auto& first=view.AccessCoin(vin[0].prevout);
    need(!first.IsSpent() && MoneyRange(first.out.nValue),"threshold missing prevout");
    const bool existing=threshold_marker(first.out.scriptPubKey);
    if(existing) {
        need(first.out.nValue==t.before.value() && first.out.scriptPubKey==t3script(t.before),"threshold prior root/value");
        need(vin[0].scriptSig.empty() && vin[0].scriptWitness.IsNull(),"threshold carrier unlocking data");
    } else {
        need(t.deposit && t.before.coins.empty() && t.before.tags.empty() && first.IsCoinBase()
             && first.nHeight==2 && vin[0].prevout.n==0,"threshold singleton bootstrap");
    }
    std::vector<CTxOut> outs;
    if(t.deposit) {
        need(vin.size()==(existing?2u:1u) && t.fee<tw::fixed_principal,"threshold funding shape or fee");
        const auto& source=view.AccessCoin(vin.back().prevout);
        need(!source.IsSpent() && !marker_any(source.out.scriptPubKey) && !source.out.scriptPubKey.IsUnspendable()
             && MoneyRange(source.out.nValue) && source.out.nValue>=CAmount(tw::fixed_principal+t.fee),"threshold funding value");
        t3append(t.before,*t.deposit);outs.emplace_back(t.before.value(),t3script(t.before));
        const auto change=source.out.nValue-CAmount(tw::fixed_principal+t.fee);
        if(change>0)outs.emplace_back(change,source.out.scriptPubKey);
    } else {
        need(existing && vin.size()==1 && !t.before.coins.empty(),"threshold spend inputs");
        const auto ctx=t3intent(t.before,vin[0].prevout,t.destination,t.fee);
        need(tw::verify(threshold_suite(),ctx,t.before.coins,*t.spend),"threshold proof rejected");
        // A duplicate with a valid proof for the current context reaches this check.
        if(!t.before.tags.insert(t.spend->input.tag).second)throw ThresholdDuplicate();
        outs.emplace_back(t.before.value(),t3script(t.before));
        outs.emplace_back(CAmount(tw::fixed_principal-t.fee),t.destination);
    }
    return outs;
}
struct ConfirmedThreshold {
    ThresholdState state;
    std::optional<COutPoint> carrier;
};
ConfirmedThreshold t3current() {
    AssertLockHeld(cs_main);need(chainActive.Height()<=10000,"threshold regtest scan height cap");
    ConfirmedThreshold live;
    for(int h=1;h<=chainActive.Height();++h) {
        CBlock block;need(ReadBlockFromDisk(block,chainActive[h],Params().GetConsensus()),"read threshold active block");
        for(const auto& ptr:block.vtx) {
            const auto& tx=*ptr;if(!threshold_type(tx))continue;
            auto t=t3decode(tx);
            if(t.deposit)t3append(live.state,*t.deposit);
            else need(live.state.tags.insert(t.spend->input.tag).second,"duplicate confirmed threshold tag");
            need(tx.vout[0].nValue==live.state.value() && tx.vout[0].scriptPubKey==t3script(live.state),"threshold history mismatch");
            live.carrier=COutPoint(tx.GetHash(),0);
        }
    }
    if(live.carrier) {
        const auto& out=pcoinsTip->AccessCoin(*live.carrier);
        need(!out.IsSpent() && out.out.scriptPubKey==t3script(live.state) && out.out.nValue==live.state.value(),"threshold carrier not live");
    }
    return live;
}
pq::Amount t3amount(const UniValue& v) {
    const auto s=v.isStr()?v.get_str():v.getValStr();
    need(!s.empty() && s.size()<=20 && s.find_first_not_of("0123456789")==s.npos,"threshold fee in atomic units");
    const auto n=std::stoull(s);need(n<tw::fixed_principal,"threshold fee range");return n;
}
CScript t3destination(const UniValue& arg) {
    CBitcoinAddress address(arg.get_str());need(address.IsValid(),"threshold exit address");
    auto dest=GetScriptForDestination(address.Get());need(ordinary_exit(dest),"threshold transparent exit");return dest;
}
UniValue t3submit(const JSONRPCRequest& request,const CMutableTransaction& tx,bool sign) {
    auto raw=EncodeHexTx(CTransaction(tx));JSONRPCRequest q=request;q.fHelp=false;
    if(sign) {
        q.strMethod="signrawtransaction";q.params=UniValue(UniValue::VARR);q.params.push_back(raw);
        auto signedtx=tableRPC.execute(q);need(find_value(signedtx,"complete").get_bool(),"threshold funding signature");
        raw=find_value(signedtx,"hex").get_str();
    }
    q.strMethod="sendrawtransaction";q.params=UniValue(UniValue::VARR);q.params.push_back(raw);return tableRPC.execute(q);
}
void t3enabled() {
    if(!enabled())throw JSONRPCError(RPC_INVALID_REQUEST,"threshold carrier requires regtest");
}
UniValue pqthresholdpool(const JSONRPCRequest& r) {
    if(r.fHelp || r.params.size()!=0)throw std::runtime_error("pqthresholdpool (confirmed regtest state)");
    t3enabled();
    try{
        LOCK(cs_main);auto p=t3current();
        UniValue o(UniValue::VOBJ),coins(UniValue::VARR),tags(UniValue::VARR);
        for(const auto& c:p.state.coins)coins.push_back(HexStr(tw::encode_coin(c)));
        for(const auto& tag:p.state.tags){
            pq::Bytes b;
            for(size_t i=0;i<tag.size();i+=4)b.push_back(uint8_t(tag[i]|(tag[i+1]<<2)|(tag[i+2]<<4)|(tag[i+3]<<6)));
            tags.push_back(HexStr(b));
        }
        o.pushKV("chain",HexStr(chain()));o.pushKV("setup_seed",HexStr(tw::setup_seed(chain())));
        o.pushKV("root",HexStr(t3root(p.state)));o.pushKV("coins",coins);o.pushKV("tags",tags);
        o.pushKV("pool_atomic",int64_t(p.state.value()));
        if(p.carrier){o.pushKV("txid",p.carrier->hash.GetHex());o.pushKV("vout",int(p.carrier->n));}
        return o;
    }catch(const std::exception& e){throw JSONRPCError(RPC_MISC_ERROR,e.what());}
}
UniValue pqthresholdintent(const JSONRPCRequest& r) {
    if(r.fHelp || r.params.size()!=2)throw std::runtime_error("pqthresholdintent exit_address fee_atomic");
    t3enabled();
    try{
        LOCK(cs_main);auto p=t3current();need(bool(p.carrier),"threshold pool empty");
        auto c=t3intent(p.state,*p.carrier,t3destination(r.params[0]),t3amount(r.params[1]));
        UniValue o(UniValue::VOBJ),ids(UniValue::VARR);
        for(const auto& id:c.prevouts)ids.push_back(HexStr(id));
        o.pushKV("context",HexStr(tw::encode_context(c)));o.pushKV("chain",HexStr(c.chain));
        o.pushKV("previous_root",HexStr(c.previous_root));o.pushKV("prevouts",ids);
        o.pushKV("principal",int64_t(c.principal));o.pushKV("fee",int64_t(c.fee));o.pushKV("destination",HexStr(c.destination));
        return o;
    }catch(const std::exception& e){throw JSONRPCError(RPC_INVALID_PARAMETER,e.what());}
}
UniValue pqthresholdmint(const JSONRPCRequest& r) {
    if(r.fHelp || r.params.size()!=3)throw std::runtime_error("pqthresholdmint funding_outpoints_json coin_hex fee_atomic");
    t3enabled();
    try{
        CMutableTransaction m;
        {
            LOCK(cs_main);auto p=t3current();ThresholdTx t;t.before=p.state;t.fee=t3amount(r.params[2]);
            need(r.params[1].isStr() && r.params[1].get_str().size()<=2*8192,"threshold note field size");
            t.deposit=tw::decode_coin(ParseHexV(r.params[1],"funded coin"));
            auto arg=r.params[0];if(arg.isStr()){UniValue d;need(d.read(arg.get_str()),"threshold funding array");arg=d;}
            m.nVersion=3;m.nType=TRANSACTION_MINT_PQ_THRESHOLD;m.vin=inputs(arg);
            need(m.vin.size()==1,"one real funding outpoint required");
            if(p.carrier)m.vin.insert(m.vin.begin(),CTxIn(*p.carrier));
            m.vExtraPayload=t3encode(t);m.vout=t3outputs(CTransaction(m),std::move(t),*pcoinsTip);
        }
        return t3submit(r,m,true);
    }catch(const std::exception& e){throw JSONRPCError(RPC_INVALID_PARAMETER,e.what());}
}
UniValue t3spend(const JSONRPCRequest& r,bool broadcast) {
    if(r.fHelp || r.params.size()!=3)throw std::runtime_error("pqthresholdspend/pqthresholdraw exit_address fee_atomic proof_hex");
    t3enabled();
    try{
        CMutableTransaction m;
        {
            LOCK(cs_main);auto p=t3current();need(bool(p.carrier),"threshold pool empty");
            ThresholdTx t;t.before=p.state;t.fee=t3amount(r.params[1]);t.destination=t3destination(r.params[0]);
            need(r.params[2].isStr() && r.params[2].get_str().size()<=2*T3_PAYLOAD,"threshold spend field size");
            t.spend=tw::decode_spend(ParseHexV(r.params[2],"threshold proof"));
            m.nVersion=3;m.nType=TRANSACTION_SPEND_PQ_THRESHOLD;m.vin.emplace_back(*p.carrier);
            // Build an ordinary raw proposal. Consensus alone decides whether the
            // supplied membership proof, approvals and tag are valid, including on replay.
            need(ordinary_exit(t.destination) && p.state.value()>=CAmount(tw::fixed_principal),"threshold exit/value");
            m.vExtraPayload=t3encode(t);
            auto projected=t.before;
            projected.tags.insert(t.spend->input.tag);
            m.vout.emplace_back(p.state.value()-CAmount(tw::fixed_principal),t3script(projected));
            m.vout.emplace_back(CAmount(tw::fixed_principal-t.fee),t.destination);
        }
        if(!broadcast)return EncodeHexTx(CTransaction(m));
        return t3submit(r,m,false);
    }catch(const std::exception& e){throw JSONRPCError(RPC_INVALID_PARAMETER,e.what());}
}

UniValue pqthresholdraw(const JSONRPCRequest& r){return t3spend(r,false);}
UniValue pqthresholdspend(const JSONRPCRequest& r){return t3spend(r,true);}

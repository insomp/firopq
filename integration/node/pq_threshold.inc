// Regtest carriers for fixed-denomination two-of-three private payments.
namespace th = sparkpq::native_bloom::threshold;
namespace tw = th::wire;
namespace packed_wire = th::packed_wire;

// The existing v3 parser and state commitment retain their original encoding.
// V4 has its own funding outpoint, transaction types, tag space and state root.
struct LegacyThresholdWire {
    using Spend = tw::Spend;
    static constexpr uint8_t version = 3;
    static constexpr int bootstrap_height = 2;
    static constexpr int mint_type = TRANSACTION_MINT_PQ_THRESHOLD;
    static constexpr int spend_type = TRANSACTION_SPEND_PQ_THRESHOLD;
    static constexpr std::string_view root_domain = "FiroPQ/private-2of3/confirmed-state/v1";
    static constexpr size_t tag_coefficients = 2 * bloom::D;
    static constexpr unsigned coefficient_bytes = 2;
    static constexpr uint16_t max_coefficient = 3;
    static constexpr auto setup_seed = tw::setup_seed;
    static constexpr auto encode_coin = tw::encode_coin;
    static constexpr auto decode_coin = tw::decode_coin;
    static constexpr auto encode_spend = tw::encode_spend;
    static constexpr auto decode_spend = tw::decode_spend;
    static constexpr auto encode_context = tw::encode_context;
    static constexpr auto verify = tw::verify;
    static pq::Bytes tag_bytes(const pq::Coeffs& tag) {
        pq::Bytes out;
        for (size_t i = 0; i < tag.size(); i += 4)
            out.push_back(uint8_t(tag[i] | (tag[i+1] << 2) | (tag[i+2] << 4) | (tag[i+3] << 6)));
        return out;
    }
};

struct PackedThresholdWire {
    using Spend = packed_wire::Spend;
    static constexpr uint8_t version = 4;
    static constexpr int bootstrap_height = 3;
    static constexpr int mint_type = TRANSACTION_MINT_PQ_PACKED;
    static constexpr int spend_type = TRANSACTION_SPEND_PQ_PACKED;
    static constexpr std::string_view root_domain = "FiroPQ/packed-private-2of3/confirmed-state/v1";
    static constexpr size_t tag_coefficients = bloom::D;
    static constexpr unsigned coefficient_bytes = 1;
    static constexpr uint16_t max_coefficient = 255;
    static constexpr auto setup_seed = packed_wire::setup_seed;
    static constexpr auto encode_coin = packed_wire::encode_coin;
    static constexpr auto decode_coin = packed_wire::decode_coin;
    static constexpr auto encode_spend = packed_wire::encode_spend;
    static constexpr auto decode_spend = packed_wire::decode_spend;
    static constexpr auto encode_context = packed_wire::encode_context;
    static constexpr auto verify = packed_wire::verify;
    static constexpr auto tag_bytes = packed_wire::tag_bytes;
};

static_assert(tw::fixed_principal == packed_wire::fixed_principal && tw::envelope_bytes == packed_wire::envelope_bytes);
constexpr size_t THRESHOLD_RECORDS=10, THRESHOLD_PAYLOAD=1000000;
void t3number(pq::Bytes& out,uint64_t v,unsigned width) {
    for(unsigned i=0;i<width;++i) out.push_back(uint8_t(v>>(8*i)));
}
void t3field(pq::Bytes& out,const pq::Bytes& b) {
    need(b.size()<=THRESHOLD_PAYLOAD && out.size()+4+b.size()<=THRESHOLD_PAYLOAD,"threshold payload limit");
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
struct ThresholdDuplicate : std::invalid_argument {
    ThresholdDuplicate() : std::invalid_argument("threshold coin already spent") {}
};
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

template<class Wire>
struct ThresholdPool {
    static bool handles(const CTransaction& t) {
        return t.nType==Wire::mint_type || t.nType==Wire::spend_type;
    }
    static bool marker_matches(const CScript& s) { return marker_any(s) && s[4]==Wire::version; }
    static const pq::OfflineSuite& suite() {
        static const pq::OfflineSuite s(Wire::setup_seed(chain()));
        return s;
    }
    struct ThresholdState {
        std::vector<th::FundedCoin> coins;
        std::set<pq::Coeffs> tags;
        CAmount value() const {
            need(tags.size()<=coins.size() && coins.size()<=THRESHOLD_RECORDS,"threshold state dimensions");
            return CAmount(coins.size()-tags.size())*CAmount(tw::fixed_principal);
        }
    };
    static void encode_state(pq::Bytes& out,const ThresholdState& state) {
        state.value();t3number(out,state.coins.size(),1);
        for(const auto& coin:state.coins) t3field(out,Wire::encode_coin(coin));
        t3number(out,state.tags.size(),1);
        for(const auto& tag:state.tags) {
            need(tag.size()==Wire::tag_coefficients,"threshold tag width");
            for(auto c:tag){need(c<=Wire::max_coefficient,"threshold tag coefficient");t3number(out,c,Wire::coefficient_bytes);}
        }
    }
    static ThresholdState decode_state(ThresholdReader& r) {
        ThresholdState st;
        const size_t coins=r.number(1);need(coins<=THRESHOLD_RECORDS,"threshold record count");
        for(size_t i=0;i<coins;++i)st.coins.push_back(Wire::decode_coin(r.field(8192)));
        const size_t tags=r.number(1);need(tags<=coins,"threshold tag count");
        for(size_t i=0;i<tags;++i) {
            pq::Coeffs tag(Wire::tag_coefficients);
            for(auto& c:tag){c=uint16_t(r.number(Wire::coefficient_bytes));need(c<=Wire::max_coefficient,"threshold tag encoding");}
            need(st.tags.empty() || *st.tags.rbegin()<tag,"threshold tag order");
            st.tags.insert(std::move(tag));
        }
        return st;
    }
    static pq::Seed root(const ThresholdState& state) {
        const auto domain=Wire::root_domain;
        const auto network=chain();pq::Bytes encoded;encode_state(encoded,state);pq::Seed root{};
        CSHA256().Write(reinterpret_cast<const unsigned char*>(domain.data()),domain.size())
            .Write(network.data(),network.size()).Write(encoded.data(),encoded.size()).Finalize(root.data());
        return root;
    }
    static CScript carrier_script(const ThresholdState& st) {
        const auto digest=root(st);pq::Bytes p{'P','Q','C',Wire::version};
        p.insert(p.end(),digest.begin(),digest.end());return CScript()<<p<<OP_DROP<<OP_TRUE;
    }
    struct ThresholdTx {
        ThresholdState before;
        pq::Amount fee{};
        std::optional<th::FundedCoin> deposit;
        std::optional<typename Wire::Spend> spend;
        CScript destination;
    };
    static pq::Bytes encode(const ThresholdTx& t) {
        need(t.deposit.has_value()!=t.spend.has_value(),"threshold operation");
        pq::Bytes data{'P','Q','T',Wire::version};encode_state(data,t.before);t3number(data,t.fee,8);
        if(t.deposit)t3field(data,Wire::encode_coin(*t.deposit));
        else {
            t3field(data,pq::Bytes(t.destination.begin(),t.destination.end()));
            t3field(data,Wire::encode_spend(*t.spend));
        }
        return data;
    }
    static ThresholdTx decode(const CTransaction& tx) {
        const auto& b=tx.vExtraPayload;
        need(b.size()>=4 && b.size()<=THRESHOLD_PAYLOAD && b[0]=='P' && b[1]=='Q' && b[2]=='T' && b[3]==Wire::version,"threshold payload");
        ThresholdReader r{b,4};ThresholdTx t;t.before=decode_state(r);t.fee=r.number(8);
        if(tx.nType==Wire::mint_type)t.deposit=Wire::decode_coin(r.field(8192));
        else {
            need(tx.nType==Wire::spend_type,"threshold type");
            const auto script=r.field(1024);t.destination=CScript(script.begin(),script.end());
            t.spend=Wire::decode_spend(r.field(THRESHOLD_PAYLOAD));
        }
        need(r.pos==b.size(),"trailing threshold payload");return t;
    }
    static tw::Context intent(const ThresholdState& st,const COutPoint& carrier,const CScript& dest,pq::Amount fee) {
        need(ordinary_exit(dest) && fee<tw::fixed_principal,"threshold exit or fee");
        tw::Context c;c.chain=chain();c.previous_root=root(st);
        c.prevouts={pq::funding_id(c.chain,seed(carrier.hash),carrier.n)};
        c.principal=tw::fixed_principal;c.fee=fee;c.destination.assign(dest.begin(),dest.end());return c;
    }
    static void append(ThresholdState& st,const th::FundedCoin& entry) {
        need(st.coins.size()<THRESHOLD_RECORDS && entry.coin.note.size()==tw::envelope_bytes &&
             entry.coin.note[0]==3,"threshold note version, size or pool capacity");
        for(const auto& prior:st.coins)need(prior.coin.key!=entry.coin.key,"duplicate threshold ownership key");
        st.coins.push_back(entry);
    }
    static std::vector<CTxOut> outputs(const CTransaction& tx,ThresholdTx t,const CCoinsViewCache& view) {
        const auto& vin=tx.vin;
        need(tx.nLockTime==0 && !vin.empty() && vin.size()<=2,"threshold input count/locktime");
        for(const auto& input:vin)need(input.nSequence==0xffffffffu,"threshold sequence");
        const auto& first=view.AccessCoin(vin[0].prevout);
        need(!first.IsSpent() && MoneyRange(first.out.nValue),"threshold missing prevout");
        const bool existing=marker_matches(first.out.scriptPubKey);
        if(existing) {
            need(first.out.nValue==t.before.value() && first.out.scriptPubKey==carrier_script(t.before),"threshold prior root/value");
            need(vin[0].scriptSig.empty() && vin[0].scriptWitness.IsNull(),"threshold carrier unlocking data");
        } else {
            need(t.deposit && t.before.coins.empty() && t.before.tags.empty() && first.IsCoinBase()
                 && first.nHeight==Wire::bootstrap_height && vin[0].prevout.n==0,"threshold singleton bootstrap");
        }
        std::vector<CTxOut> outs;
        if(t.deposit) {
            need(vin.size()==(existing?2u:1u) && t.fee<tw::fixed_principal,"threshold funding shape or fee");
            const auto& source=view.AccessCoin(vin.back().prevout);
            need(!source.IsSpent() && !marker_any(source.out.scriptPubKey) && !source.out.scriptPubKey.IsUnspendable()
                 && MoneyRange(source.out.nValue) && source.out.nValue>=CAmount(tw::fixed_principal+t.fee),"threshold funding value");
            append(t.before,*t.deposit);outs.emplace_back(t.before.value(),carrier_script(t.before));
            const auto change=source.out.nValue-CAmount(tw::fixed_principal+t.fee);
            if(change>0)outs.emplace_back(change,source.out.scriptPubKey);
        } else {
            need(existing && vin.size()==1 && !t.before.coins.empty(),"threshold spend inputs");
            const auto ctx=intent(t.before,vin[0].prevout,t.destination,t.fee);
            need(Wire::verify(suite(),ctx,t.before.coins,*t.spend),"threshold proof rejected");
            // A duplicate with a valid proof for the current context reaches this check.
            if(!t.before.tags.insert(t.spend->input.tag).second)throw ThresholdDuplicate();
            outs.emplace_back(t.before.value(),carrier_script(t.before));
            outs.emplace_back(CAmount(tw::fixed_principal-t.fee),t.destination);
        }
        return outs;
    }
    struct ConfirmedThreshold {
        ThresholdState state;
        std::optional<COutPoint> carrier;
    };
    static ConfirmedThreshold current() {
        AssertLockHeld(cs_main);need(chainActive.Height()<=10000,"threshold regtest scan height cap");
        ConfirmedThreshold live;
        for(int h=1;h<=chainActive.Height();++h) {
            CBlock block;need(ReadBlockFromDisk(block,chainActive[h],Params().GetConsensus()),"read threshold active block");
            for(const auto& ptr:block.vtx) {
                const auto& tx=*ptr;if(!handles(tx))continue;
                auto t=decode(tx);
                if(t.deposit)append(live.state,*t.deposit);
                else need(live.state.tags.insert(t.spend->input.tag).second,"duplicate confirmed threshold tag");
                need(tx.vout[0].nValue==live.state.value() && tx.vout[0].scriptPubKey==carrier_script(live.state),"threshold history mismatch");
                live.carrier=COutPoint(tx.GetHash(),0);
            }
        }
        if(live.carrier) {
            const auto& out=pcoinsTip->AccessCoin(*live.carrier);
            need(!out.IsSpent() && out.out.scriptPubKey==carrier_script(live.state) && out.out.nValue==live.state.value(),"threshold carrier not live");
        }
        return live;
    }
    static UniValue pool_rpc(const JSONRPCRequest& r) {
        if(r.fHelp || r.params.size()!=0)throw std::runtime_error(r.strMethod+" (confirmed regtest state)");
        t3enabled();
        try{
            LOCK(cs_main);auto p=current();
            UniValue o(UniValue::VOBJ),coins(UniValue::VARR),tags(UniValue::VARR);
            for(const auto& c:p.state.coins)coins.push_back(HexStr(Wire::encode_coin(c)));
            for(const auto& tag:p.state.tags){
                tags.push_back(HexStr(Wire::tag_bytes(tag)));
            }
            o.pushKV("chain",HexStr(chain()));o.pushKV("setup_seed",HexStr(Wire::setup_seed(chain())));
            o.pushKV("root",HexStr(root(p.state)));o.pushKV("coins",coins);o.pushKV("tags",tags);
            o.pushKV("pool_atomic",int64_t(p.state.value()));
            if(p.carrier){o.pushKV("txid",p.carrier->hash.GetHex());o.pushKV("vout",int(p.carrier->n));}
            return o;
        }catch(const std::exception& e){throw JSONRPCError(RPC_MISC_ERROR,e.what());}
    }
    static UniValue intent_rpc(const JSONRPCRequest& r) {
        if(r.fHelp || r.params.size()!=2)throw std::runtime_error(r.strMethod+" exit_address fee_atomic");
        t3enabled();
        try{
            LOCK(cs_main);auto p=current();need(bool(p.carrier),"threshold pool empty");
            auto c=intent(p.state,*p.carrier,t3destination(r.params[0]),t3amount(r.params[1]));
            UniValue o(UniValue::VOBJ),ids(UniValue::VARR);
            for(const auto& id:c.prevouts)ids.push_back(HexStr(id));
            o.pushKV("context",HexStr(Wire::encode_context(c)));o.pushKV("chain",HexStr(c.chain));
            o.pushKV("previous_root",HexStr(c.previous_root));o.pushKV("prevouts",ids);
            o.pushKV("principal",int64_t(c.principal));o.pushKV("fee",int64_t(c.fee));o.pushKV("destination",HexStr(c.destination));
            return o;
        }catch(const std::exception& e){throw JSONRPCError(RPC_INVALID_PARAMETER,e.what());}
    }
    static UniValue mint_rpc(const JSONRPCRequest& r) {
        if(r.fHelp || r.params.size()!=3)throw std::runtime_error(r.strMethod+" funding_outpoints_json coin_hex fee_atomic");
        t3enabled();
        try{
            CMutableTransaction m;
            {
                LOCK(cs_main);auto p=current();ThresholdTx t;t.before=p.state;t.fee=t3amount(r.params[2]);
                need(r.params[1].isStr() && r.params[1].get_str().size()<=2*8192,"threshold note field size");
                t.deposit=Wire::decode_coin(ParseHexV(r.params[1],"funded coin"));
                auto arg=r.params[0];if(arg.isStr()){UniValue d;need(d.read(arg.get_str()),"threshold funding array");arg=d;}
                m.nVersion=3;m.nType=Wire::mint_type;m.vin=inputs(arg);
                need(m.vin.size()==1,"one real funding outpoint required");
                if(p.carrier)m.vin.insert(m.vin.begin(),CTxIn(*p.carrier));
                m.vExtraPayload=encode(t);m.vout=outputs(CTransaction(m),std::move(t),*pcoinsTip);
            }
            return t3submit(r,m,true);
        }catch(const std::exception& e){throw JSONRPCError(RPC_INVALID_PARAMETER,e.what());}
    }
    static UniValue spend(const JSONRPCRequest& r,bool broadcast) {
        if(r.fHelp || r.params.size()!=3)throw std::runtime_error(r.strMethod+" exit_address fee_atomic proof_hex");
        t3enabled();
        try{
            CMutableTransaction m;
            {
                LOCK(cs_main);auto p=current();need(bool(p.carrier),"threshold pool empty");
                ThresholdTx t;t.before=p.state;t.fee=t3amount(r.params[1]);t.destination=t3destination(r.params[0]);
                need(r.params[2].isStr() && r.params[2].get_str().size()<=2*THRESHOLD_PAYLOAD,"threshold spend field size");
                t.spend=Wire::decode_spend(ParseHexV(r.params[2],"threshold proof"));
                m.nVersion=3;m.nType=Wire::spend_type;m.vin.emplace_back(*p.carrier);
                // Build an ordinary raw proposal. Consensus alone decides whether the
                // supplied authorization and tag are valid, including on replay.
                need(ordinary_exit(t.destination) && p.state.value()>=CAmount(tw::fixed_principal),"threshold exit/value");
                m.vExtraPayload=encode(t);
                auto projected=t.before;
                projected.tags.insert(t.spend->input.tag);
                m.vout.emplace_back(p.state.value()-CAmount(tw::fixed_principal),carrier_script(projected));
                m.vout.emplace_back(CAmount(tw::fixed_principal-t.fee),t.destination);
            }
            if(!broadcast)return EncodeHexTx(CTransaction(m));
            return t3submit(r,m,false);
        }catch(const std::exception& e){throw JSONRPCError(RPC_INVALID_PARAMETER,e.what());}
    }

    static UniValue raw_rpc(const JSONRPCRequest& r){return spend(r,false);}
    static UniValue spend_rpc(const JSONRPCRequest& r){return spend(r,true);}
};

using ThresholdV3 = ThresholdPool<LegacyThresholdWire>;
using PackedV4 = ThresholdPool<PackedThresholdWire>;

// Regtest-only shielded FIRO and two fixed test assets. Each transition spends
// the unique carrier UTXO. Its script commits to the complete ordered note
// history, spent nullifiers and remaining FIRO reserve.
namespace asset {
namespace legacy = sparkpq::shielded;
namespace v6 = sparkpq::shielded::v6;
namespace shared = sparkpq::shielded::v7::transfer;
namespace old_notes = pq::wallet;
namespace new_notes = v6::wallet;
constexpr CAmount bootstrap_fee = 1000000;
using Amounts = std::array<uint64_t,3>;
constexpr Amounts fixed_issuance{100000000,100000000,80000000};
// PQA03 is authorized only for the v6 bootstrap. PQA01, PQA02 and all
// confirmed state-root encodings keep their historical meanings.
constexpr uint8_t variable_mint_version = 3;
constexpr uint8_t shared_spend_version = 4;
uint64_t read_rpc_amount(const UniValue& value) {
    need(value.isStr() || value.isNum(),"asset issuance amount must be a positive integer");
    const auto& decimal=value.getValStr();
    need(!decimal.empty() && decimal.front()>='1' && decimal.front()<='9',"asset issuance amount must be a positive integer");
    uint64_t amount{};
    const char* end=decimal.data()+decimal.size();
    const auto parsed=std::from_chars(decimal.data(),end,amount);
    need(parsed.ec==std::errc{} && parsed.ptr==end,"asset issuance amount out of range or malformed");
    return amount;
}
constexpr size_t max_notes = 63;
constexpr size_t max_payload = 990000; // Below one full regtest block including its coinbase.
struct Duplicate : std::exception {};

struct LegacyWire {
    using Note = th::FundedCoin;
    using Transfer = legacy::transfer::Transfer;
    using Context = legacy::transfer::Context;
    using Tag = std::array<uint8_t,64>;
    static constexpr int mint = TRANSACTION_MINT_PQ_ASSET, spend = TRANSACTION_SPEND_PQ_ASSET;
    static constexpr uint8_t version = 5, payload_version = 1;
    static constexpr int bootstrap_height = 4;
    static constexpr std::string_view domain = "FiroPQ/shielded-three-asset/state/v1";
    static constexpr auto note_size = old_notes::shielded_note_bytes;
    static constexpr auto encode_note = old_notes::encode_shielded_note;
    static constexpr auto decode_note = old_notes::decode_shielded_note;
    static constexpr auto setup = old_notes::shielded_wallet_domain;
    static Transfer decode_spend(int, const pq::Bytes& bytes) {
        return legacy::transfer::decode(bytes);
    }
    static constexpr auto verify = legacy::transfer::verify;
    static Tag pack(const pq::Coeffs& c) {
        Tag tag{};need(c.size()==tag.size(),"asset nullifier width");
        for(size_t i=0;i<c.size();++i) {
            need(c[i]<=255,"asset nullifier octet");
            tag[i]=static_cast<uint8_t>(c[i]);
        }
        return tag;
    }
    static bool valid_issuance(const Note& note,size_t asset,uint64_t amount) {
        const auto expected=legacy::values::commit(legacy::values::Opening{uint8_t(asset),amount,{}});
        const auto& commitment=note.coin.commitment;
        if(expected.size()!=2*commitment.size()) return false;
        for(size_t j=0;j<commitment.size();++j)
            if(commitment[j]!=uint16_t(expected[2*j]|(uint16_t(expected[2*j+1])<<8)))return false;
        return true;
    }
};

struct DiversifiedWire {
    using Note = v6::FundedCoin;
    using Transfer = std::variant<v6::transfer::Transfer,shared::Transfer>;
    using Context = v6::transfer::Context;
    using Tag = v6::member::PackedTag;
    static constexpr int mint = TRANSACTION_MINT_PQ_ASSET_V6, spend = TRANSACTION_SPEND_PQ_ASSET_V6;
    static constexpr uint8_t version = 6, payload_version = 2;
    static constexpr int bootstrap_height = 5;
    static constexpr std::string_view domain = "FiroPQ/shielded-three-asset/state/v2";
    static constexpr auto note_size = new_notes::shielded_note_bytes;
    static constexpr auto encode_note = new_notes::encode_shielded_note;
    static constexpr auto decode_note = new_notes::decode_shielded_note;
    static constexpr auto setup = new_notes::shielded_wallet_domain;
    static Transfer decode_spend(int type,const pq::Bytes& bytes) {
        if(type==TRANSACTION_SPEND_PQ_ASSET_SHARED)return shared::decode(bytes);
        need(type==spend,"asset spend type");
        return v6::transfer::decode(bytes);
    }
    static bool verify(const pq::OfflineSuite& suite,const Context& ctx,
                       const std::vector<Note>& ledger,const Transfer& tx) {
        if(const auto* old=std::get_if<v6::transfer::Transfer>(&tx))
            return v6::transfer::verify(suite,ctx,ledger,*old);
        return shared::verify(suite,{ctx.chain,ctx.previous_root,ctx.prevout_id},ledger,std::get<shared::Transfer>(tx));
    }
    static constexpr auto pack = v6::member::pack_tag;
    static bool valid_issuance(const Note& note,size_t asset,uint64_t amount) {
        return new_notes::verify_bootstrap_note(chain(),note,uint8_t(asset),amount);
    }
};

template<class Wire>
struct Pool {
    using Note = typename Wire::Note;
    using Transfer = typename Wire::Transfer;
    using Tag = typename Wire::Tag;
    struct Genesis {
        Amounts amounts;
        std::array<Note,3> notes;
    };
    struct State {
        CAmount reserve{};
        std::vector<Note> ledger;
        std::set<Tag> spent;
    };
    struct Operation {
        State before;
        std::variant<Genesis,Transfer> body;
    };
    static bool handles(const CTransaction& tx) {
        return tx.nType==Wire::mint || tx.nType==Wire::spend ||
               (Wire::version==6 && tx.nType==TRANSACTION_SPEND_PQ_ASSET_SHARED);
    }
    static bool marker_matches(const CScript& s) { return marker_any(s) && s[4]==Wire::version; }
    static pq::Bytes take(ThresholdReader& r,size_t count) {
        need(count<=r.bytes.size()-r.pos,"short asset field");
        const auto first=r.bytes.begin()+r.pos;
        r.pos+=count;return {first,first+count};
    }
    static Genesis read_genesis(ThresholdReader& r,bool explicit_amounts) {
        Genesis g{fixed_issuance,{}};
        if(explicit_amounts) {
            for(auto& amount:g.amounts){
                amount=r.number(8);
                need(amount>0,"asset issuance amount must be positive");
            }
            need(g.amounts[0]<=uint64_t(MAX_MONEY),"asset native issuance amount out of range");
        }
        for(auto& note:g.notes)note=Wire::decode_note(take(r,Wire::note_size));
        return g;
    }
    static pq::Bytes encode_state(const State& state) {
        need(MoneyRange(state.reserve) && state.ledger.size()<=max_notes && state.spent.size()<=state.ledger.size(),"asset state dimensions");
        pq::Bytes bytes;
        bytes.reserve(10+state.ledger.size()*Wire::note_size+state.spent.size()*std::tuple_size_v<Tag>);
        t3number(bytes,state.reserve,8);
        bytes.push_back(uint8_t(state.ledger.size()));
        for(const auto& entry:state.ledger) {
            const auto record=Wire::encode_note(entry);
            bytes.insert(bytes.end(),record.begin(),record.end());
        }
        bytes.push_back(uint8_t(state.spent.size()));
        for(const auto& tag:state.spent)bytes.insert(bytes.end(),tag.begin(),tag.end());
        return bytes;
    }
    static State read_state(ThresholdReader& r) {
        State state;
        const uint64_t value=r.number(8);
        need(value<=uint64_t(MAX_MONEY),"asset reserve");
        state.reserve=CAmount(value);
        const auto count=r.number(1);need(count<=max_notes,"asset ledger bound");
        state.ledger.reserve(count);
        for(size_t i=0;i<count;++i)state.ledger.push_back(Wire::decode_note(take(r,Wire::note_size)));
        const auto spent=r.number(1);need(spent<=count,"asset nullifier count");
        for(size_t i=0;i<spent;++i) {
            Tag tag{};const auto bytes=take(r,tag.size());
            std::copy(bytes.begin(),bytes.end(),tag.begin());
            if constexpr (Wire::version==6) (void)v6::member::unpack_tag(tag);
            need(state.spent.empty() || *state.spent.rbegin()<tag,"asset nullifier order");
            state.spent.insert(tag);
        }
        return state;
    }
    static pq::Seed root(const State& state) {
        constexpr std::string_view domain=Wire::domain;
        const auto network=chain();const auto bytes=encode_state(state);pq::Seed digest{};
        CSHA256().Write(reinterpret_cast<const uint8_t*>(domain.data()),domain.size())
            .Write(network.data(),network.size()).Write(bytes.data(),bytes.size()).Finalize(digest.data());
        return digest;
    }
    static CScript script(const State& state) {
        const auto digest=root(state);pq::Bytes p{'P','Q','C',Wire::version};
        p.insert(p.end(),digest.begin(),digest.end());return CScript()<<p<<OP_DROP<<OP_TRUE;
    }
    static pq::Seed prevout_id(const COutPoint& out) { return pq::funding_id(chain(),seed(out.hash),out.n); }
    static Operation decode(const CTransaction& tx) {
        const auto& bytes=tx.vExtraPayload;
        need(handles(tx) && bytes.size()>=4 && bytes.size()<=max_payload &&
             bytes[0]=='P' && bytes[1]=='Q' && bytes[2]=='A',"asset payload");
        const bool variable=Wire::version==6 && tx.nType==Wire::mint && bytes[3]==variable_mint_version;
        const bool shared_spend=Wire::version==6 && tx.nType==TRANSACTION_SPEND_PQ_ASSET_SHARED;
        const uint8_t expected=shared_spend?shared_spend_version:Wire::payload_version;
        need(bytes[3]==expected || variable,"asset payload version");
        ThresholdReader r{bytes,4};
        Operation t;t.before=read_state(r);
        if(tx.nType==Wire::mint)t.body=read_genesis(r,variable);
        else t.body=Wire::decode_spend(tx.nType,take(r,bytes.size()-r.pos));
        need(r.pos==bytes.size(),"trailing asset bytes");
        return t;
    }
    static pq::Bytes payload(const State& before,const pq::Bytes& body,uint8_t version=Wire::payload_version) {
        pq::Bytes bytes{'P','Q','A',version};
        const auto state=encode_state(before);
        need(bytes.size()+state.size()+body.size()<=max_payload,"asset transaction size");
        bytes.insert(bytes.end(),state.begin(),state.end());
        bytes.insert(bytes.end(),body.begin(),body.end());return bytes;
    }
    static void append(State& state,const Note& note) {
        need(state.ledger.size()<max_notes,"asset ledger capacity");
        for(const auto& existing:state.ledger)need(existing.coin.key!=note.coin.key,"duplicate asset owner key");
        state.ledger.push_back(note);
    }
    static void issue(State& state,const Genesis& genesis) {
        need(state.reserve==0 && state.ledger.empty() && state.spent.empty(),"asset genesis prior");
        for(size_t i=0;i<genesis.notes.size();++i) {
            need(Wire::valid_issuance(genesis.notes[i],i,genesis.amounts[i]),"asset issuance commitment");
            append(state,genesis.notes[i]);
        }
        state.reserve=CAmount(genesis.amounts[0]);
    }
    template<class Spend>
    static void apply_spend(State& state,const Spend& tx,bool check_spent) {
        need(tx.fee<=uint64_t(state.reserve),"asset fee exceeds reserve");
        for(const auto& nullifier:tx.nullifiers) {
            const auto inserted=state.spent.insert(Wire::pack(nullifier)).second;
            if(check_spent && !inserted)throw Duplicate();
        }
        for(const auto& output:tx.outputs)append(state,output);
        state.reserve-=CAmount(tx.fee);
    }
    static void apply(State& state,const Transfer& tx,bool check_spent) {
        if constexpr (Wire::version==6)
            std::visit([&](const auto& spend){ apply_spend(state,spend,check_spent); },tx);
        else
            apply_spend(state,tx,check_spent);
    }
    static std::vector<CTxOut> outputs(const CTransaction& tx,Operation op,const CCoinsViewCache& view) {
        need(tx.nLockTime==0 && tx.vin.size()==1 && tx.vin[0].nSequence==CTxIn::SEQUENCE_FINAL,"asset input/locktime");
        const auto& input=tx.vin[0];const auto& source=view.AccessCoin(input.prevout);
        need(!source.IsSpent() && MoneyRange(source.out.nValue),"missing asset funding");
        if(auto genesis=std::get_if<Genesis>(&op.body)) {
            need(source.IsCoinBase() && source.nHeight==Wire::bootstrap_height && input.prevout.n==0 &&
                 !source.out.scriptPubKey.IsUnspendable() && !marker_any(source.out.scriptPubKey),"asset singleton bootstrap outpoint");
            need(source.out.nValue>=bootstrap_fee &&
                 genesis->amounts[0]<=uint64_t(source.out.nValue-bootstrap_fee),"asset bootstrap reserve");
            issue(op.before,*genesis);
            std::vector<CTxOut> out{CTxOut(op.before.reserve,script(op.before))};
            const auto change=source.out.nValue-op.before.reserve-bootstrap_fee;
            if(change>0)out.emplace_back(change,source.out.scriptPubKey);
            return out;
        }
        need(marker_matches(source.out.scriptPubKey) && source.out.nValue==op.before.reserve &&
             source.out.scriptPubKey==script(op.before) && !op.before.ledger.empty(),"asset previous root/reserve");
        need(input.scriptSig.empty() && input.scriptWitness.IsNull(),"asset carrier unlocking data");
        const auto& transfer=std::get<Transfer>(op.body);
        const typename Wire::Context ctx{chain(),root(op.before),prevout_id(input.prevout)};
        static const pq::OfflineSuite suite(Wire::setup(chain()));
        need(Wire::verify(suite,ctx,op.before.ledger,transfer),"asset transfer proof rejected");
        apply(op.before,transfer,true);
        return {CTxOut(op.before.reserve,script(op.before))};
    }
    struct Confirmed { State state; std::optional<COutPoint> carrier; };
    static Confirmed current() {
        AssertLockHeld(cs_main);
        for(int h=chainActive.Height();h>=Wire::bootstrap_height;--h) {
            CBlock block;need(ReadBlockFromDisk(block,chainActive[h],Params().GetConsensus()),"read active asset block");
            for(auto iter=block.vtx.rbegin();iter!=block.vtx.rend();++iter) {
                const auto& tx=**iter;if(!handles(tx))continue;
                auto op=decode(tx);
                if(auto genesis=std::get_if<Genesis>(&op.body))issue(op.before,*genesis);
                else apply(op.before,std::get<Transfer>(op.body),true);
                const COutPoint out(tx.GetHash(),0);const auto& coin=pcoinsTip->AccessCoin(out);
                need(!coin.IsSpent() && coin.out.nValue==op.before.reserve && coin.out.scriptPubKey==script(op.before),"asset carrier history");
                return {std::move(op.before),out};
            }
        }
        return {};
    }
    static void require_rpc(const JSONRPCRequest& r,size_t argc,const std::string& usage) {
        if(r.fHelp || r.params.size()!=argc)throw std::runtime_error(r.strMethod+usage);
        if(!enabled())throw JSONRPCError(RPC_INVALID_REQUEST,"shielded asset pool requires regtest");
    }
    static UniValue pool_rpc(const JSONRPCRequest& r) {
        require_rpc(r,0," (confirmed shielded regtest notes and spent nullifiers)");
        try {
            LOCK(cs_main);const auto live=current();
            UniValue o(UniValue::VOBJ),records(UniValue::VARR),tags(UniValue::VARR);
            for(const auto& entry:live.state.ledger)records.push_back(HexStr(Wire::encode_note(entry)));
            for(const auto& tag:live.state.spent)tags.push_back(HexStr(tag));
            o.pushKV("chain",HexStr(chain()));o.pushKV("root",HexStr(root(live.state)));
            o.pushKV("notes",records);o.pushKV("tags",tags);o.pushKV("pool_atomic",int64_t(live.state.reserve));
            if(live.carrier) {
                o.pushKV("txid",live.carrier->hash.GetHex());o.pushKV("vout",int(live.carrier->n));
                o.pushKV("prevout_id",HexStr(prevout_id(*live.carrier)));
            }
            return o;
        } catch(const std::exception& e){throw JSONRPCError(RPC_MISC_ERROR,e.what());}
    }
    static UniValue bootstrap_rpc(const JSONRPCRequest& r) {
        const bool variable=Wire::version==6 && r.params.size()==4;
        require_rpc(r,variable?4:1,Wire::version==6
            ? " bootstrap_bundle_hex [firo_atomic usdc_atomic usdt_atomic] (three positive integer amounts in base units)"
            : " bootstrap_bundle_hex (three ordered genesis notes)");
        try {
            need(r.params[0].isStr() && r.params[0].get_str().size()==6*Wire::note_size,"asset bootstrap bundle size");
            const auto records=ParseHexV(r.params[0],"bootstrap bundle");
            pq::Bytes body;
            if(variable)for(size_t i=1;i<=3;++i)t3number(body,read_rpc_amount(r.params[i]),8);
            body.insert(body.end(),records.begin(),records.end());
            CMutableTransaction tx;tx.nVersion=3;tx.nType=Wire::mint;
            {
                LOCK(cs_main);need(chainActive.Height()>=Wire::bootstrap_height,"missing asset funding block");
                CBlock block;need(ReadBlockFromDisk(block,chainActive[Wire::bootstrap_height],Params().GetConsensus()),"read asset funding block");
                tx.vin.emplace_back(COutPoint(block.vtx.at(0)->GetHash(),0));
                tx.vExtraPayload=payload(State{},body,variable?variable_mint_version:Wire::payload_version);
                CTransaction draft(tx);tx.vout=outputs(draft,decode(draft),*pcoinsTip);
            }
            return t3submit(r,tx,true);
        } catch(const std::exception& e){throw JSONRPCError(RPC_INVALID_PARAMETER,e.what());}
    }
    static UniValue raw_rpc(const JSONRPCRequest& r) {return raw(r,Wire::spend,Wire::payload_version);}
    static UniValue shared_raw_rpc(const JSONRPCRequest& r) {
        static_assert(Wire::version==6);
        return raw(r,TRANSACTION_SPEND_PQ_ASSET_SHARED,shared_spend_version);
    }
    static UniValue raw(const JSONRPCRequest& r,int type,uint8_t version) {
        require_rpc(r,1," transfer_frame_hex (construct a shielded asset carrier transaction)");
        try {
            need(r.params[0].isStr() && r.params[0].get_str().size()<=2*max_payload,"asset frame size");
            const auto frame=ParseHexV(r.params[0],"asset frame");const auto transfer=Wire::decode_spend(type,frame);
            LOCK(cs_main);auto live=current();need(bool(live.carrier),"asset pool empty");
            CMutableTransaction tx;tx.nVersion=3;tx.nType=type;
            tx.vin.emplace_back(*live.carrier);tx.vExtraPayload=payload(live.state,frame,version);
            apply(live.state,transfer,false);
            tx.vout.emplace_back(live.state.reserve,script(live.state));
            return EncodeHexTx(CTransaction(tx));
        } catch(const std::exception& e){throw JSONRPCError(RPC_INVALID_PARAMETER,e.what());}
    }
};
using V5 = Pool<LegacyWire>;
using V6 = Pool<DiversifiedWire>;
bool handles(const CTransaction& tx) { return V5::handles(tx) || V6::handles(tx); }
} // namespace asset

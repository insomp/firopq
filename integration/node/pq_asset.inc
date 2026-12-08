// Regtest-only shielded FIRO and two fixed test assets. Each transition spends
// the unique carrier UTXO. Its script commits to the complete ordered note
// history, spent nullifiers and remaining FIRO reserve.
namespace asset {
namespace legacy = sparkpq::shielded;
namespace v6 = sparkpq::shielded::v6;
namespace old_notes = pq::wallet;
namespace new_notes = v6::wallet;
constexpr CAmount bootstrap_fee = 1000000;
constexpr std::array<uint64_t,3> issuance{100000000,100000000,80000000};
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
    static constexpr auto decode_transfer = legacy::transfer::decode;
    static constexpr auto verify = legacy::transfer::verify;
    static Tag pack(const pq::Coeffs& c) {
        Tag tag{};need(c.size()==tag.size(),"asset nullifier width");
        for(size_t i=0;i<c.size();++i) {
            need(c[i]<=255,"asset nullifier octet");
            tag[i]=static_cast<uint8_t>(c[i]);
        }
        return tag;
    }
    static auto issuance_commitment(const Note&,size_t i) {
        return legacy::values::commit(legacy::values::Opening{uint8_t(i),issuance[i],{}});
    }
};

struct DiversifiedWire {
    using Note = v6::FundedCoin;
    using Transfer = v6::transfer::Transfer;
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
    static constexpr auto decode_transfer = v6::transfer::decode;
    static constexpr auto verify = v6::transfer::verify;
    static constexpr auto pack = v6::member::pack_tag;
    static auto issuance_commitment(const Note& note,size_t i) {
        return v6::values::commit(v6::values::Opening{uint8_t(i),issuance[i],new_notes::bootstrap_blind(chain(),note,uint8_t(i))});
    }
};

template<class Wire>
struct Pool {
    using Note = typename Wire::Note;
    using Transfer = typename Wire::Transfer;
    using Tag = typename Wire::Tag;
    using Genesis = std::array<Note,3>;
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
        return tx.nType==Wire::mint || tx.nType==Wire::spend;
    }
    static bool marker_matches(const CScript& s) { return marker_any(s) && s[4]==Wire::version; }
    static pq::Bytes take(ThresholdReader& r,size_t count) {
        need(count<=r.bytes.size()-r.pos,"short asset field");
        const auto first=r.bytes.begin()+r.pos;
        r.pos+=count;return {first,first+count};
    }
    static Genesis read_genesis(ThresholdReader& r) {
        Genesis g;
        for(auto& note:g)note=Wire::decode_note(take(r,Wire::note_size));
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
        const std::array<uint8_t,4> magic{'P','Q','A',Wire::payload_version};
        need(handles(tx) && bytes.size()>=magic.size() && bytes.size()<=max_payload &&
             std::equal(magic.begin(),magic.end(),bytes.begin()),"asset payload");
        ThresholdReader r{bytes,4};
        Operation t;t.before=read_state(r);
        if(tx.nType==Wire::mint)t.body=read_genesis(r);
        else t.body=Wire::decode_transfer(take(r,bytes.size()-r.pos));
        need(r.pos==bytes.size(),"trailing asset bytes");
        return t;
    }
    static pq::Bytes payload(const State& before,const pq::Bytes& body) {
        pq::Bytes bytes{'P','Q','A',Wire::payload_version};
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
        for(size_t i=0;i<genesis.size();++i) {
            const auto expected=Wire::issuance_commitment(genesis[i],i);
            const auto& commitment=genesis[i].coin.commitment;
            need(expected.size()==2*commitment.size(),"asset issuance commitment width");
            for(size_t j=0;j<commitment.size();++j)
                need(commitment[j]==uint16_t(expected[2*j]|(uint16_t(expected[2*j+1])<<8)),"asset issuance commitment");
            append(state,genesis[i]);
        }
        state.reserve=issuance[0];
    }
    static void apply(State& state,const Transfer& tx,bool check_spent) {
        need(tx.fee<=uint64_t(state.reserve),"asset fee exceeds reserve");
        for(const auto& nullifier:tx.nullifiers) {
            const auto inserted=state.spent.insert(Wire::pack(nullifier)).second;
            if(check_spent && !inserted)throw Duplicate();
        }
        for(const auto& output:tx.outputs)append(state,output);
        state.reserve-=CAmount(tx.fee);
    }
    static std::vector<CTxOut> outputs(const CTransaction& tx,Operation op,const CCoinsViewCache& view) {
        need(tx.nLockTime==0 && tx.vin.size()==1 && tx.vin[0].nSequence==CTxIn::SEQUENCE_FINAL,"asset input/locktime");
        const auto& input=tx.vin[0];const auto& source=view.AccessCoin(input.prevout);
        need(!source.IsSpent() && MoneyRange(source.out.nValue),"missing asset funding");
        if(auto genesis=std::get_if<Genesis>(&op.body)) {
            need(source.IsCoinBase() && source.nHeight==Wire::bootstrap_height && input.prevout.n==0 &&
                 !source.out.scriptPubKey.IsUnspendable() && !marker_any(source.out.scriptPubKey),"asset singleton bootstrap outpoint");
            need(source.out.nValue>=CAmount(issuance[0])+bootstrap_fee,"asset bootstrap reserve");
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
        require_rpc(r,1," bootstrap_bundle_hex (three ordered genesis notes)");
        try {
            need(r.params[0].isStr() && r.params[0].get_str().size()==6*Wire::note_size,"asset bootstrap bundle size");
            const auto bytes=ParseHexV(r.params[0],"bootstrap bundle");
            CMutableTransaction tx;tx.nVersion=3;tx.nType=Wire::mint;
            {
                LOCK(cs_main);need(chainActive.Height()>=Wire::bootstrap_height,"missing asset funding block");
                CBlock block;need(ReadBlockFromDisk(block,chainActive[Wire::bootstrap_height],Params().GetConsensus()),"read asset funding block");
                tx.vin.emplace_back(COutPoint(block.vtx.at(0)->GetHash(),0));
                tx.vExtraPayload=payload(State{},bytes);
                CTransaction draft(tx);tx.vout=outputs(draft,decode(draft),*pcoinsTip);
            }
            return t3submit(r,tx,true);
        } catch(const std::exception& e){throw JSONRPCError(RPC_INVALID_PARAMETER,e.what());}
    }
    static UniValue raw_rpc(const JSONRPCRequest& r) {
        require_rpc(r,1," transfer_frame_hex (construct a shielded asset carrier transaction)");
        try {
            need(r.params[0].isStr() && r.params[0].get_str().size()<=2*max_payload,"asset frame size");
            const auto frame=ParseHexV(r.params[0],"asset frame");const auto transfer=Wire::decode_transfer(frame);
            LOCK(cs_main);auto live=current();need(bool(live.carrier),"asset pool empty");
            CMutableTransaction tx;tx.nVersion=3;tx.nType=Wire::spend;
            tx.vin.emplace_back(*live.carrier);tx.vExtraPayload=payload(live.state,frame);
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

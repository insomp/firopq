// Regtest-only shielded FIRO and two fixed test assets. Each transition spends
// the unique carrier UTXO. Its script commits to the complete ordered note
// history, spent nullifiers and remaining FIRO reserve.
namespace asset {
namespace tr = sparkpq::shielded::transfer;
namespace val = sparkpq::shielded::values;
namespace notes = pq::wallet;
constexpr int bootstrap_height = 4;
constexpr CAmount bootstrap_fee = 1000000;
constexpr std::array<uint64_t,3> issuance{100000000,100000000,80000000};
constexpr size_t max_notes = 63;
constexpr size_t max_payload = 990000; // Below one full regtest block including its coinbase.
using Tag = std::array<uint8_t,64>;
using Genesis = std::array<th::FundedCoin,3>;
struct State {
    CAmount reserve{};
    std::vector<th::FundedCoin> ledger;
    std::set<Tag> spent;
};
struct Operation {
    State before;
    std::variant<Genesis,tr::Transfer> body;
};
bool handles(const CTransaction& tx) {
    return tx.nType==TRANSACTION_MINT_PQ_ASSET || tx.nType==TRANSACTION_SPEND_PQ_ASSET;
}
bool marker_matches(const CScript& s) { return marker_any(s) && s[4]==5; }
Tag tag_bytes(const pq::Coeffs& c) {
    need(c.size()==64,"asset nullifier width");
    Tag tag{};
    for(size_t i=0;i<c.size();++i) {
        need(c[i]<=255,"asset nullifier octet");
        tag[i]=static_cast<uint8_t>(c[i]);
    }
    return tag;
}
pq::Bytes take(ThresholdReader& r,size_t count) {
    need(count<=r.bytes.size()-r.pos,"short asset field");
    const auto first=r.bytes.begin()+r.pos;
    r.pos+=count;return {first,first+count};
}
Genesis read_genesis(ThresholdReader& r) {
    Genesis g;
    for(auto& note:g)note=notes::decode_shielded_note(take(r,notes::shielded_note_bytes));
    return g;
}
pq::Bytes encode_state(const State& state) {
    need(MoneyRange(state.reserve) && state.ledger.size()<=max_notes && state.spent.size()<=state.ledger.size(),"asset state dimensions");
    pq::Bytes bytes;
    bytes.reserve(10+state.ledger.size()*notes::shielded_note_bytes+state.spent.size()*64);
    t3number(bytes,state.reserve,8);
    bytes.push_back(uint8_t(state.ledger.size()));
    for(const auto& entry:state.ledger) {
        const auto record=notes::encode_shielded_note(entry);
        bytes.insert(bytes.end(),record.begin(),record.end());
    }
    bytes.push_back(uint8_t(state.spent.size()));
    for(const auto& tag:state.spent)bytes.insert(bytes.end(),tag.begin(),tag.end());
    return bytes;
}
State read_state(ThresholdReader& r) {
    State state;
    const uint64_t value=r.number(8);
    need(value<=uint64_t(MAX_MONEY),"asset reserve");
    state.reserve=CAmount(value);
    const auto count=r.number(1);need(count<=max_notes,"asset ledger bound");
    state.ledger.reserve(count);
    for(size_t i=0;i<count;++i)state.ledger.push_back(notes::decode_shielded_note(take(r,notes::shielded_note_bytes)));
    const auto spent=r.number(1);need(spent<=count,"asset nullifier count");
    for(size_t i=0;i<spent;++i) {
        Tag tag{};const auto bytes=take(r,tag.size());
        std::copy(bytes.begin(),bytes.end(),tag.begin());
        need(state.spent.empty() || *state.spent.rbegin()<tag,"asset nullifier order");
        state.spent.insert(tag);
    }
    return state;
}
pq::Seed root(const State& state) {
    constexpr std::string_view domain="FiroPQ/shielded-three-asset/state/v1";
    const auto network=chain();const auto bytes=encode_state(state);pq::Seed digest{};
    CSHA256().Write(reinterpret_cast<const uint8_t*>(domain.data()),domain.size())
        .Write(network.data(),network.size()).Write(bytes.data(),bytes.size()).Finalize(digest.data());
    return digest;
}
CScript script(const State& state) {
    const auto digest=root(state);pq::Bytes p{'P','Q','C',5};
    p.insert(p.end(),digest.begin(),digest.end());return CScript()<<p<<OP_DROP<<OP_TRUE;
}
pq::Seed prevout_id(const COutPoint& out) { return pq::funding_id(chain(),seed(out.hash),out.n); }
Operation decode(const CTransaction& tx) {
    const auto& bytes=tx.vExtraPayload;
    const std::array<uint8_t,4> magic{'P','Q','A',1};
    need(handles(tx) && bytes.size()>=magic.size() && bytes.size()<=max_payload &&
         std::equal(magic.begin(),magic.end(),bytes.begin()),"asset payload");
    ThresholdReader r{bytes,4};
    Operation t;t.before=read_state(r);
    if(tx.nType==TRANSACTION_MINT_PQ_ASSET)t.body=read_genesis(r);
    else t.body=tr::decode(take(r,bytes.size()-r.pos));
    need(r.pos==bytes.size(),"trailing asset bytes");
    return t;
}
pq::Bytes payload(const State& before,const pq::Bytes& body) {
    pq::Bytes bytes{'P','Q','A',1};
    const auto state=encode_state(before);
    need(bytes.size()+state.size()+body.size()<=max_payload,"asset transaction size");
    bytes.insert(bytes.end(),state.begin(),state.end());
    bytes.insert(bytes.end(),body.begin(),body.end());return bytes;
}
void append(State& state,const th::FundedCoin& note) {
    need(state.ledger.size()<max_notes,"asset ledger capacity");
    for(const auto& existing:state.ledger)need(existing.coin.key!=note.coin.key,"duplicate asset owner key");
    state.ledger.push_back(note);
}
void issue(State& state,const Genesis& genesis) {
    need(state.reserve==0 && state.ledger.empty() && state.spent.empty(),"asset genesis prior");
    for(size_t i=0;i<genesis.size();++i) {
        const auto expected=val::commit(val::Opening{uint8_t(i),issuance[i],{}});
        const auto& commitment=genesis[i].coin.commitment;
        for(size_t j=0;j<commitment.size();++j)
            need(commitment[j]==uint16_t(expected[2*j]|(uint16_t(expected[2*j+1])<<8)),"asset issuance commitment");
        append(state,genesis[i]);
    }
    state.reserve=issuance[0];
}
struct Duplicate : std::exception {};
void apply(State& state,const tr::Transfer& tx,bool check_spent) {
    need(tx.fee<=uint64_t(state.reserve),"asset fee exceeds reserve");
    for(const auto& nullifier:tx.nullifiers) {
        const auto inserted=state.spent.insert(tag_bytes(nullifier)).second;
        if(check_spent && !inserted)throw Duplicate();
    }
    for(const auto& output:tx.outputs)append(state,output);
    state.reserve-=CAmount(tx.fee);
}
std::vector<CTxOut> outputs(const CTransaction& tx,Operation op,const CCoinsViewCache& view) {
    need(tx.nLockTime==0 && tx.vin.size()==1 && tx.vin[0].nSequence==CTxIn::SEQUENCE_FINAL,"asset input/locktime");
    const auto& input=tx.vin[0];const auto& source=view.AccessCoin(input.prevout);
    need(!source.IsSpent() && MoneyRange(source.out.nValue),"missing asset funding");
    if(auto genesis=std::get_if<Genesis>(&op.body)) {
        need(source.IsCoinBase() && source.nHeight==bootstrap_height && input.prevout.n==0 &&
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
    const auto& transfer=std::get<tr::Transfer>(op.body);
    const tr::Context ctx{chain(),root(op.before),prevout_id(input.prevout)};
    static const pq::OfflineSuite suite(notes::shielded_wallet_domain(chain()));
    need(tr::verify(suite,ctx,op.before.ledger,transfer),"asset transfer proof rejected");
    apply(op.before,transfer,true);
    return {CTxOut(op.before.reserve,script(op.before))};
}
struct Confirmed { State state; std::optional<COutPoint> carrier; };
Confirmed current() {
    AssertLockHeld(cs_main);
    for(int h=chainActive.Height();h>=bootstrap_height;--h) {
        CBlock block;need(ReadBlockFromDisk(block,chainActive[h],Params().GetConsensus()),"read active asset block");
        for(auto iter=block.vtx.rbegin();iter!=block.vtx.rend();++iter) {
            const auto& tx=**iter;if(!handles(tx))continue;
            auto op=decode(tx);
            if(auto genesis=std::get_if<Genesis>(&op.body))issue(op.before,*genesis);
            else apply(op.before,std::get<tr::Transfer>(op.body),true);
            const COutPoint out(tx.GetHash(),0);const auto& coin=pcoinsTip->AccessCoin(out);
            need(!coin.IsSpent() && coin.out.nValue==op.before.reserve && coin.out.scriptPubKey==script(op.before),"asset carrier history");
            return {std::move(op.before),out};
        }
    }
    return {};
}
void require_rpc(const JSONRPCRequest& r,size_t argc,const char* usage) {
    if(r.fHelp || r.params.size()!=argc)throw std::runtime_error(usage);
    if(!enabled())throw JSONRPCError(RPC_INVALID_REQUEST,"shielded asset pool requires regtest");
}
UniValue pool_rpc(const JSONRPCRequest& r) {
    require_rpc(r,0,"pqassetpool (confirmed shielded regtest notes and spent nullifiers)");
    try {
        LOCK(cs_main);const auto live=current();
        UniValue o(UniValue::VOBJ),records(UniValue::VARR),tags(UniValue::VARR);
        for(const auto& entry:live.state.ledger)records.push_back(HexStr(notes::encode_shielded_note(entry)));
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
UniValue bootstrap_rpc(const JSONRPCRequest& r) {
    require_rpc(r,1,"pqassetbootstrap bootstrap_bundle_hex (three ordered genesis notes)");
    try {
        need(r.params[0].isStr() && r.params[0].get_str().size()==6*notes::shielded_note_bytes,"asset bootstrap bundle size");
        const auto bytes=ParseHexV(r.params[0],"bootstrap bundle");
        CMutableTransaction tx;tx.nVersion=3;tx.nType=TRANSACTION_MINT_PQ_ASSET;
        {
            LOCK(cs_main);need(chainActive.Height()>=bootstrap_height,"missing asset funding block");
            CBlock block;need(ReadBlockFromDisk(block,chainActive[bootstrap_height],Params().GetConsensus()),"read asset funding block");
            tx.vin.emplace_back(COutPoint(block.vtx.at(0)->GetHash(),0));
            tx.vExtraPayload=payload(State{},bytes);
            CTransaction draft(tx);tx.vout=outputs(draft,decode(draft),*pcoinsTip);
        }
        return t3submit(r,tx,true);
    } catch(const std::exception& e){throw JSONRPCError(RPC_INVALID_PARAMETER,e.what());}
}
UniValue raw_rpc(const JSONRPCRequest& r) {
    require_rpc(r,1,"pqassetraw transfer_frame_hex (construct an unsigned shielded asset carrier transaction)");
    try {
        need(r.params[0].isStr() && r.params[0].get_str().size()<=2*max_payload,"asset frame size");
        const auto frame=ParseHexV(r.params[0],"asset frame");const auto transfer=tr::decode(frame);
        LOCK(cs_main);auto live=current();need(bool(live.carrier),"asset pool empty");
        CMutableTransaction tx;tx.nVersion=3;tx.nType=TRANSACTION_SPEND_PQ_ASSET;
        tx.vin.emplace_back(*live.carrier);tx.vExtraPayload=payload(live.state,frame);
        apply(live.state,transfer,false);
        tx.vout.emplace_back(live.state.reserve,script(live.state));
        return EncodeHexTx(CTransaction(tx));
    } catch(const std::exception& e){throw JSONRPCError(RPC_INVALID_PARAMETER,e.what());}
}
} // namespace asset

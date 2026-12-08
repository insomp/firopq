// Exercise the same internal state transitions as the regtest daemon. Building
// them into this test translation unit avoids exposing a test-only node API.
#include "pq_node.cpp"
#include <iostream>

namespace {
namespace asset = pqnode::asset;
using Pool = asset::V6;

void check(bool ok, const char* message) {
    if (!ok) throw std::runtime_error(message);
}

template<class Operation>
void expect_rejection(const char* expected, Operation operation) {
    try {
        operation();
    } catch (const std::invalid_argument& e) {
        check(std::string_view(e.what()) == expected, e.what());
        return;
    }
    throw std::runtime_error(std::string("accepted invalid transition: ") + expected);
}

Pool::Note note(uint16_t key) {
    Pool::Note result{};
    result.coin.key = {key};
    return result;
}

Pool::State ledger(uint16_t count) {
    Pool::State state;
    state.reserve = 2000;
    for (uint16_t key = 1; key <= count; ++key) Pool::append(state, note(key));
    return state;
}

template<class Transfer>
Pool::Transfer payment(uint8_t asset_id) {
    Transfer transfer{};
    transfer.fee = 1;
    if constexpr (std::is_same_v<Transfer, asset::single::Transfer>) transfer.fee_asset = asset_id;
    uint16_t digit = 1;
    for (auto& tag : transfer.nullifiers) tag.assign(64, digit++);
    uint16_t key = 101;
    for (auto& output : transfer.outputs) output = note(key++);
    return transfer;
}

void capacity() {
    const auto first = uint256S("01"), second = uint256S("02"), third = uint256S("03");
    const auto token_payment = payment<asset::single::Transfer>(1);
    auto state = ledger(60);
    Pool::apply(state, first, token_payment, true);
    check(state.ledger.size() == 62 && state.pending_here && state.reserve == 2000, "single-asset reservation");
    expect_rejection("unreserved token fee receipt", [&]{
        auto forged = state;
        Pool::collect(forged, second, first, note(222));
    });
    Pool::collect(state, second, second, note(223));
    check(state.ledger.size() == 63 && !state.pending_count() && state.reserve == 2000, "immediate fee claim");
    expect_rejection("asset ledger capacity", [&]{
        auto crowded = ledger(61);
        Pool::apply(crowded, first, token_payment, true);
    });

    for (const auto& historical : {payment<asset::v6::transfer::Transfer>(0), payment<asset::shared::Transfer>(0)}) {
        expect_rejection("asset ledger capacity", [&]{
            auto crowded = ledger(59);
            crowded.pending_here = true;
            Pool::apply(crowded, second, historical, true);
        });
        auto allowed = ledger(58);
        allowed.pending_here = true;
        Pool::apply(allowed, second, historical, true);
        check(allowed.reserve == 1999 && allowed.ledger.size() == 62 &&
              allowed.pending.count(second) && !allowed.pending_here, "historical payment preserved fee slot");
        Pool::collect(allowed, third, second, note(230));
        check(allowed.ledger.size() == 63 && !allowed.pending_count(), "delayed fee claim");
    }
}

void provenance_and_encoding() {
    const auto first = uint256S("01"), second = uint256S("02"), third = uint256S("03");
    auto pending = ledger(60);
    pending.pending.insert(first);
    pending.pending_here = true;
    expect_rejection("duplicate token fee reservation", [&]{
        auto duplicate = pending;
        Pool::resolve_receipt(duplicate, first);
    });
    expect_rejection("unreserved token fee receipt", [&]{
        auto forged = pending;
        Pool::collect(forged, second, third, note(224));
    });
    Pool::collect(pending, second, first, note(224));
    Pool::collect(pending, third, second, note(225));
    check(!pending.pending_count(), "both original receipts redeemed");

    Pool::State base;
    check(Pool::encode_state(base) == pqnode::pq::Bytes(10, 0), "historical empty state encoding");
    for (unsigned char flags : {0, 64}) {
        pqnode::pq::Bytes bytes(8, 0);
        bytes.push_back(0x80);
        bytes.push_back(flags);
        pqnode::ThresholdReader reader{bytes, 0};
        expect_rejection("asset pending claim encoding", [&]{ (void)Pool::read_state(reader); });
    }

    base.pending = {first, second};
    base.pending_here = true;
    const auto encoded = Pool::encode_state(base);
    pqnode::ThresholdReader reader{encoded, 0};
    const auto roundtrip = Pool::read_state(reader);
    check(roundtrip.pending == base.pending && roundtrip.pending_here && reader.pos == encoded.size(),
          "canonical reservation set");
    for (bool duplicate : {false, true}) {
        auto broken = encoded;
        auto begin = broken.begin() + 10;  // reserve, ledger count and pending flags
        if (duplicate) std::copy(first.begin(), first.end(), begin + 32);
        else std::swap_ranges(begin, begin + 32, begin + 32);
        pqnode::ThresholdReader bad_reader{broken, 0};
        expect_rejection("token fee reservation order", [&]{ (void)Pool::read_state(bad_reader); });
    }
}
} // namespace

int main() {
    try {
        capacity();
        provenance_and_encoding();
        std::cout << "Token fee capacity, provenance and canonical encoding passed\n";
        return 0;
    } catch (const std::exception& e) {
        std::cerr << e.what() << '\n';
        return 1;
    }
}

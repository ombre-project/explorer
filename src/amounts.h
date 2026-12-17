// Ombre: amounts as decimal text, exactly, from the integer number of atomic units.
//
// Upstream printed amounts through a double, which carries about 16 significant digits. Ombre's amounts
// reach 18 (9 decimal places and up to 1,000,000,000 OMB), so a claim of millions of OMB in block 1 lost
// its last digits. This header has no dependencies, so that tests/ombre can compile it on its own.

#ifndef OMBRE_EXPLORER_AMOUNTS_H
#define OMBRE_EXPLORER_AMOUNTS_H

#include <cctype>
#include <cstdint>
#include <string>

namespace xmreg
{

// `amount` atomic units of a coin with `places` decimal places, printed with `decimals` of them (at most
// `places`), rounded half up.
inline std::string
exact_amount_to_str(uint64_t amount, unsigned places, unsigned decimals)
{
    if (decimals > places)
        decimals = places;

    uint64_t dropped = 1;               // 10^(places - decimals): the part that is rounded away

    for (unsigned i = decimals; i < places; ++i)
        dropped *= 10;

    uint64_t kept = amount / dropped;

    if (dropped > 1 && amount % dropped >= dropped / 2)
        ++kept;

    if (decimals == 0)
        return std::to_string(kept);

    uint64_t scale = 1;                 // 10^decimals

    for (unsigned i = 0; i < decimals; ++i)
        scale *= 10;

    std::string fraction = std::to_string(kept % scale);

    fraction.insert(0, decimals - fraction.size(), '0');

    return std::to_string(kept / scale) + "." + fraction;
}

// The number of decimal places in a fmt format such as "{:0.6f}", or `otherwise` if it names none.
inline unsigned
decimals_in_format(const std::string& format, unsigned otherwise)
{
    const size_t dot = format.find('.');

    if (dot == std::string::npos)
        return otherwise;

    unsigned decimals {0};
    size_t i = dot + 1;

    for (; i < format.size() && std::isdigit(static_cast<unsigned char>(format[i])); ++i)
        decimals = decimals * 10 + static_cast<unsigned>(format[i] - '0');

    return i > dot + 1 ? decimals : otherwise;
}

}

#endif

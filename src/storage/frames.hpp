#pragma once

#include <string>
#include <string_view>
#include <vector>

namespace pqrt::storage {

struct DecodedLog {
    std::vector<std::string> events;
    std::size_t valid_bytes;
};

std::string encode_frame(std::string_view event);
DecodedLog decode_frames(std::string_view bytes);

} // namespace pqrt::storage

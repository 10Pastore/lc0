#pragma once
#include <optional>
#include <string>
#include <vector>
#include "chess/position.h"
namespace lczero {
std::optional<Move> ProbePolyglotBook(const Position&, const std::string&, const std::vector<std::string>&);
}

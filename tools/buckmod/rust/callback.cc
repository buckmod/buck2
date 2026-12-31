#include <cstddef>

extern "C" std::size_t right();

extern "C" std::size_t callback() {
    return right();
}

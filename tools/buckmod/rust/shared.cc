#include <cstddef>

extern "C" std::size_t next();
extern "C" std::size_t right();

int main() {
    return next() == 0 && right() == 1 ? 0 : 1;
}

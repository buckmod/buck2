#include <cstddef>

extern "C" std::size_t left();

int main() {
    return left() == 1 && left() == 23 ? 0 : 1;
}

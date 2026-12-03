#include <climits>
#include <iostream>
#include <string>

int main() {
    long long a = 0;
    long long b = 0;
    if (!(std::cin >> a >> b)) {
        return 2;
    }
    std::string extra;
    if (std::cin >> extra) {
        return 2;
    }
    if ((b > 0 && a > LLONG_MAX - b) || (b < 0 && a < LLONG_MIN - b)) {
        return 3;
    }
    std::cout << (a + b) << '\n';
    return 0;
}

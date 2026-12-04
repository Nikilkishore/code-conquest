CXX ?= g++
CXXFLAGS ?= -O2 -Wall -Wextra -std=c++17

conquest: engine/main.cpp engine/game.hpp engine/process.hpp engine/config.hpp
	$(CXX) $(CXXFLAGS) -o $@ engine/main.cpp

clean:
	rm -f conquest

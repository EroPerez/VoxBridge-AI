CXX ?= g++
CXXFLAGS ?= -std=c++17 -O2 -Wall -Wextra -Wpedantic -Werror
SRC := native/audio-core/src/vox_audio.cpp
TEST := native/audio-core/tests/test_audio.cpp
INC := native/audio-core/include
.PHONY: test sanitize clean
test: build/audio-test
	./build/audio-test
build/audio-test: $(SRC) $(TEST) $(INC)/vox_audio.h
	mkdir -p build
	$(CXX) $(CXXFLAGS) -I$(INC) $(SRC) $(TEST) -o $@
sanitize:
	mkdir -p build
	$(CXX) -std=c++17 -Wall -Wextra -Wpedantic -Werror -g -O1 -fsanitize=address,undefined -fno-omit-frame-pointer -I$(INC) $(SRC) $(TEST) -o build/audio-test-san
	./build/audio-test-san
clean:
	rm -rf build

# Hashed, fully pinned dependency locks (see locks/README.md). Regenerate
# after editing any requirements-*.txt; requires `uv` on PATH.
.PHONY: locks lock-check
locks:
	python3 scripts/update_locks.py
lock-check:
	python3 scripts/update_locks.py --check

.PHONY: library
library: build/libvox_audio.a
build/vox_audio.o: $(SRC) $(INC)/vox_audio.h
	mkdir -p build
	$(CXX) $(CXXFLAGS) -fPIC -I$(INC) -c $(SRC) -o $@
build/libvox_audio.a: build/vox_audio.o
	$(AR) rcs $@ $<

.PHONY: linux-adapter-test shared
shared: build/libvox_audio.so
build/libvox_audio.so: build/vox_audio.o
	$(CXX) -shared $< -o $@
linux-adapter-test: shared
	python3 -m unittest discover -s tests -p 'test_linux*.py' -v

.PHONY: pcm-router-test
pcm-router-test: build/pcm-router-test
	./build/pcm-router-test
build/pcm-router-test: $(SRC) native/audio-core/tests/test_pcm_router.cpp adapters/windows/pcm_router.hpp $(INC)/vox_audio.h
	mkdir -p build
	$(CXX) $(CXXFLAGS) -I$(INC) -Iadapters/windows $(SRC) native/audio-core/tests/test_pcm_router.cpp -o $@

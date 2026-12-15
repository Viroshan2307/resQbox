test: test_protocol test_detector
	./test_protocol
	for f in ../../tests/data/*.csv; do echo "$$f"; ./test_detector $$f; done
test_protocol: test_protocol.c test_vectors.h ../include/resqbox_protocol.h
	$(CC) -std=c99 -Wall -Wextra -O2 -o $@ test_protocol.c -lcrypto
test_detector: test_detector.cpp ../wokwi/detector.h
	$(CXX) -std=c++11 -Wall -Wextra -O2 -o $@ test_detector.cpp
clean:
	rm -f test_protocol test_detector

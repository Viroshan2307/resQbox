test: test_protocol
	./test_protocol
test_protocol: test_protocol.c test_vectors.h ../include/resqbox_protocol.h
	$(CC) -std=c99 -Wall -Wextra -O2 -o $@ test_protocol.c -lcrypto
clean:
	rm -f test_protocol

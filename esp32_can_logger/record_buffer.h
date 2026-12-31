// Ring buffer that keeps every record until the laptop has confirmed it.
// One task writes (push), one task reads (all other functions).
#pragma once
#include <atomic>
#include <cstdint>
#include <cstdlib>

struct __attribute__((packed)) Record {
  uint8_t type;
  uint8_t flags;  // frame: bit 0 = 29 bit ID, bit 1 = remote frame
  uint8_t dlc;
  uint8_t reserved;  // status: battery voltage in 20 mV, 0 = not measured
  uint32_t id;       // frame: CAN ID; status: PCAN status bits; hello: version; error: code
  uint64_t time_us;  // time since the device started
  uint32_t seq;      // counts every CAN frame, also lost ones, so the app can see gaps
  uint8_t data[8];
};
static_assert(sizeof(Record) == 28, "wireless.py expects 28 bytes");

class RecordBuffer {
 public:
  // Takes the largest power of two up to wanted that fits into memory.
  bool begin(uint32_t wanted) {
    for (size_ = wanted; size_ >= 256; size_ /= 2) {
      records_ = (Record *)malloc(size_ * sizeof(Record));
      if (records_) return true;
    }
    return false;
  }

  uint32_t size() const { return size_; }

  void push(const Record &record) {
    uint32_t head = head_.load();
    if (head - tail_.load() >= size_) return;  // full: the gap in seq shows the loss
    records_[head & (size_ - 1)] = record;
    head_.store(head + 1);
  }

  // Returns the next record to send, or nullptr. It stays in the buffer until confirmed.
  const Record *next() {
    if (sent_ == head_.load()) return nullptr;
    return &records_[sent_++ & (size_ - 1)];
  }

  // The laptop has everything up to seq: free the space.
  void confirm(uint32_t seq) { release(seq, sent_); }

  // For the SD card: everything returned by next() is done.
  void freeSent() { tail_.store(sent_); }

  // The same laptop is back: continue after the last record it received.
  void resume(uint32_t seq) {
    release(seq, head_.load());
    sent_ = tail_.load();
  }

  void clear() {
    sent_ = head_.load();
    tail_.store(sent_);
  }

 private:
  void release(uint32_t seq, uint32_t end) {
    uint32_t tail = tail_.load();
    while (tail != end && (int32_t)(records_[tail & (size_ - 1)].seq - seq) <= 0) tail++;
    tail_.store(tail);
  }

  Record *records_ = nullptr;
  uint32_t size_ = 0;
  uint32_t sent_ = 0;
  std::atomic<uint32_t> head_{0}, tail_{0};
};

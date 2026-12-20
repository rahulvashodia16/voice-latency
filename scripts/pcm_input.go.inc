
// The SIP caller still sends PCMU over RTP. Only the bridge-to-agent hop changes.
type pcmInput struct {
	room *Room
	sequence uint32
}

func (*pcmInput) SampleRate() int { return RoomSampleRate }
func (*pcmInput) String() string { return "PCM to LiveKit" }
func (*pcmInput) Close() error { return nil }

func (w *pcmInput) WriteSample(samples msdk.PCM16Sample) error {
	if len(samples) != 480 {
		return fmt.Errorf("expected 10 ms of mono PCM, got %d samples", len(samples))
	}
	buf := make([]byte, 968)
	copy(buf, "PCM1")
	binary.LittleEndian.PutUint32(buf[4:], w.sequence)
	w.sequence++
	for i, v := range samples {
		binary.LittleEndian.PutUint16(buf[8+2*i:], uint16(v))
	}
	return w.room.SendData(lksdk.UserData(buf), lksdk.WithDataPublishReliable(true), lksdk.WithDataPublishTopic("pcm"))
}

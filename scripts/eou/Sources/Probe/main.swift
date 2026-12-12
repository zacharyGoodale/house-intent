import Foundation
import AVFoundation
import FluidAudio

func send(_ object: [String: Any]) throws {
    let data = try JSONSerialization.data(withJSONObject: object)
    FileHandle.standardOutput.write(data + Data([10]))
}
let signalOnly = CommandLine.arguments.contains("--signal-only")
let size: StreamingChunkSize = CommandLine.arguments.last == "320" ? .ms320 : .ms160
let manager = StreamingEouAsrManager(chunkSize: size, eouDebounceMs: 0)
let format = AVAudioFormat(standardFormatWithSampleRate: 16000, channels: 1)!
try await manager.loadModels()
try send(["ready": true])
while let line = readLine() {
    if line == "reset" {
        await manager.reset()
        try send(["reset": true])
        continue
    }
    guard let data = Data(base64Encoded: line), data.count == 2560,
          let buf = AVAudioPCMBuffer(pcmFormat: format, frameCapacity: 1280) else { break }
    buf.frameLength = 1280
    let dst = buf.floatChannelData![0]
    data.withUnsafeBytes { raw in
        for i in 0..<1280 {
            dst[i] = Float(raw.loadUnaligned(fromByteOffset: i*2, as: Int16.self)) / 32768
        }
    }
    _ = try await manager.process(audioBuffer: buf)
    if signalOnly {
        try send(["eou": await manager.eouDetected])
    } else {
        try send(["eou": await manager.eouDetected, "text": await manager.getPartialTranscript()])
    }
}

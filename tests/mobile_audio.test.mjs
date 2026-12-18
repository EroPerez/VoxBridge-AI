import assert from "node:assert/strict";
import {Resampler, Segmenter, route, originalAudio, requiresInference, toBase64, decodePCM} from "../voxbridge/mobile/audio.js";

for(const rate of [16000,44100,48000]) {
 let count=0;const r=new Resampler(rate);r.feed(new Float32Array(rate).fill(.25),x=>{count++;assert.equal(x,8192);});
 assert.equal(count,16000);
}
const segments=new Segmenter();const emitted=[];
for(let i=0;i<10;i++)segments.feed(new Int16Array(320).fill(2000),x=>emitted.push(x));
for(let i=0;i<20;i++)segments.feed(new Int16Array(320),x=>emitted.push(x));
assert.equal(emitted.length,1);assert.equal(emitted[0].byteLength,30*640);
const encoded=toBase64(emitted[0]);const samples=decodePCM(encoded);assert.equal(samples[0],2000/32768);
assert.equal(originalAudio(route("es","en","translate")),false);
assert.equal(originalAudio(route("en","en","normalize")),false);
assert.equal(originalAudio(route("es","en","mute")),false);
assert.equal(originalAudio(route("es","en","captions")),true);
assert.equal(requiresInference(route("es","en","original")),false);
assert.throws(()=>route("es","en","normalize"));
console.log("Mobile PCM resampling, segmentation, codec and route isolation tests passed");

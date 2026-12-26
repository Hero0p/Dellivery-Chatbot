// One voice call with Gemini Live. The browser carries the audio; our server gives the token, keeps
// the transcript and decides every action. Nothing here books anything.
import { api } from "../api.js";

const SPEAKER_RATE = 24000; // Gemini always answers at 24 kHz
const GREET = "The customer has just joined the call. Greet them, say you are Dellivery's AI agent, and ask your first question.";

export async function startCall(path, { onEnd, onStatus, onSummary }) {
  const mic = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true, channelCount: 1 } });
  const audio = new AudioContext();
  let socket;
  let ended = false;
  let timer;
  let playing = [];
  let playAt = 0;
  let lines = Promise.resolve(); // transcript lines are saved one after the other
  let actions = Promise.resolve(); // and so are function calls
  let customer = ""; // what they are saying now
  let agent = "";
  let heard = ""; // what they said since the last answer from our server

  function end(failed = false) {
    if (ended) return;
    ended = true;
    clearTimeout(timer);
    flush("customer");
    flush("bot");
    socket?.close();
    mic.getTracks().forEach((track) => track.stop());
    audio.close();
    window.removeEventListener("pagehide", leave);
    if (socket) lines.finally(() => api(`${path}/voice/end`, { method: "POST" }).catch(() => {}));
    onEnd(failed);
  }

  function leave() {
    fetch(`${path}/voice/end`, { method: "POST", keepalive: true });
    end();
  }

  function send(message) {
    if (!ended && socket.readyState === WebSocket.OPEN) socket.send(JSON.stringify(message));
  }

  function flush(sender) {
    const text = (sender === "customer" ? customer : agent).trim();
    if (sender === "customer") customer = "";
    else agent = "";
    if (!text) return;
    lines = lines.then(async () => {
      try {
        const answer = await api(`${path}/voice/line`, { method: "POST", body: { sender, text: text.slice(0, 2000) } });
        if (answer.end) end();
        else if (answer.tell_customer) {
          send({ clientContent: { turns: [{ role: "user", parts: [{ text: `Correct what you just said. Say exactly: ${answer.tell_customer}` }] }], turnComplete: true } });
        }
      } catch {
        // The transcript line is lost, but the call and every booking still work.
      }
    });
  }

  function silence() {
    playing.forEach((source) => source.stop());
    playing = [];
    playAt = 0;
  }

  function play(data) {
    const pcm = new Int16Array(Uint8Array.from(atob(data), (c) => c.charCodeAt(0)).buffer);
    const buffer = audio.createBuffer(1, pcm.length, SPEAKER_RATE);
    buffer.getChannelData(0).set(Float32Array.from(pcm, (sample) => sample / 32768));
    const source = audio.createBufferSource();
    source.buffer = buffer;
    source.connect(audio.destination);
    playAt = Math.max(playAt, audio.currentTime + 0.05);
    source.start(playAt);
    playAt += buffer.duration;
    playing.push(source);
    source.onended = () => {
      playing = playing.filter((other) => other !== source);
    };
  }

  async function act(call) {
    if (call.name === "confirm") {
      // The words can arrive just after the function call that rests on them.
      for (let i = 0; i < 15 && !(heard + customer).trim(); i += 1) await new Promise((done) => setTimeout(done, 100));
    }
    const { day = null, slot = null } = call.args || {};
    const said = `${heard} ${customer}`.trim().slice(-2000);
    flush("customer");
    await lines;
    if (ended) return;
    let answer;
    try {
      answer = await api(`${path}/voice/action`, { method: "POST", body: { action: call.name, day, slot, heard: said } });
    } catch {
      answer = { tell_customer: "", confirmed: false, error: "This did not work and nothing was changed. Say so, and ask the customer to use the chat." };
    }
    heard = "";
    onSummary(answer.state === "CONFIRMING" ? answer.tell_customer : "");
    send({ toolResponse: { functionResponses: [{ id: call.id, name: call.name, response: answer }] } });
    if (answer.end) endWhenQuiet();
  }

  // Let the agent finish its last sentence, then hang up.
  function endWhenQuiet() {
    const deadline = Date.now() + 15000;
    let spoke = false;
    const check = setInterval(() => {
      spoke = spoke || playing.length > 0;
      if (ended || Date.now() > deadline || (spoke && playing.length === 0)) {
        clearInterval(check);
        end();
      }
    }, 700);
  }

  async function receive(event) {
    const message = JSON.parse(typeof event.data === "string" ? event.data : await event.data.text());
    if (ended) return;
    if (message.setupComplete) {
      const node = new AudioWorkletNode(audio, "mic");
      node.port.onmessage = ({ data }) => {
        send({ realtimeInput: { audio: { mimeType: "audio/pcm;rate=16000", data: btoa(String.fromCharCode(...new Uint8Array(data))) } } });
      };
      audio.createMediaStreamSource(mic).connect(node);
      send({ clientContent: { turns: [{ role: "user", parts: [{ text: GREET }] }], turnComplete: true } });
      onStatus("live");
    }
    const content = message.serverContent;
    if (content?.interrupted) silence();
    if (content?.inputTranscription?.text) {
      if (agent) flush("bot");
      customer += content.inputTranscription.text;
      heard += content.inputTranscription.text;
    }
    if (content?.outputTranscription?.text) {
      if (customer) flush("customer");
      agent += content.outputTranscription.text;
    }
    content?.modelTurn?.parts?.forEach((part) => part.inlineData && play(part.inlineData.data));
    if (content?.turnComplete) flush("bot");
    // Not awaited: a confirm waits for the customer's words, and they arrive through this function.
    for (const call of message.toolCall?.functionCalls || []) actions = actions.then(() => act(call));
  }

  try {
    await audio.audioWorklet.addModule("/mic-worklet.js");
    await audio.resume();
    const call = await api(`${path}/voice/start`, { method: "POST" });
    socket = new WebSocket(`${call.url}?access_token=${encodeURIComponent(call.token)}`);
    let queue = Promise.resolve();
    socket.onopen = () => send({ setup: { model: call.model } });
    socket.onmessage = (event) => {
      queue = queue.then(() => receive(event)).catch(() => end(true));
    };
    socket.onclose = () => end(audio.state !== "closed");
    timer = setTimeout(() => end(), call.max_seconds * 1000);
    window.addEventListener("pagehide", leave);
  } catch (failure) {
    end(true);
    throw failure;
  }
  // Something was typed or tapped in the chat during the call, and our server has answered it there.
  function tell(answer) {
    heard = "";
    onSummary("");
    send({ clientContent: { turns: [{ role: "user", parts: [{ text: `The customer just used the chat on the screen, and the server answered there. Tell the customer this now: ${answer}` }] }], turnComplete: true } });
  }
  return { end, tell };
}

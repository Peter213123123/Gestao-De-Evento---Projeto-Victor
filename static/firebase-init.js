// Inicialização do Firebase Web SDK com detecção automática de emuladores locais.
// Em localhost / 127.0.0.1 conecta no Auth Emulator (127.0.0.1:9099) e Firestore Emulator (127.0.0.1:8080).
// Em produção, só inicializa o SDK cliente se window.__FIREBASE_WEB_CONFIG__ (com apiKey) estiver definido.

import { initializeApp } from "https://www.gstatic.com/firebasejs/10.14.1/firebase-app.js";
import {
  getAuth,
  connectAuthEmulator,
  createUserWithEmailAndPassword,
  signInWithEmailAndPassword,
  signOut,
} from "https://www.gstatic.com/firebasejs/10.14.1/firebase-auth.js";
import {
  getFirestore,
  connectFirestoreEmulator,
} from "https://www.gstatic.com/firebasejs/10.14.1/firebase-firestore.js";

const isLocalhost = ["localhost", "127.0.0.1", "[::1]"].includes(window.location.hostname);

const firebaseConfig = window.__FIREBASE_WEB_CONFIG__ || {
  apiKey: isLocalhost ? "demo-local-api-key" : "",
  authDomain: "gestaodeeventosacademicos.firebaseapp.com",
  projectId: "gestaodeeventosacademicos",
};

async function initFirebase() {
  if (!isLocalhost && !firebaseConfig.apiKey) {
    window.firebaseServices = { isLocalhost: false, isEmulator: false, auth: null, firestore: null };
    return window.firebaseServices;
  }

  const app = initializeApp(firebaseConfig);
  const auth = getAuth(app);
  const firestore = getFirestore(app);

  if (isLocalhost) {
    connectAuthEmulator(auth, "http://127.0.0.1:9099", { disableWarnings: true });
    connectFirestoreEmulator(firestore, "127.0.0.1", 8080);
  }

  window.firebaseServices = {
    isLocalhost,
    isEmulator: isLocalhost,
    app,
    auth,
    firestore,
    createUserWithEmailAndPassword,
    signInWithEmailAndPassword,
    signOut,
  };
  return window.firebaseServices;
}

window.firebaseReady = initFirebase().catch((err) => {
  console.warn("Firebase Web SDK não inicializado:", err);
  window.firebaseServices = { isLocalhost, isEmulator: false, auth: null, firestore: null };
  return window.firebaseServices;
});

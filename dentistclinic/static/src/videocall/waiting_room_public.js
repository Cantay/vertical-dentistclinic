/** Klinik: hasta görüşme sayfası bekleme odası (sohbet açık, arama hekimden gelir). */
import { DiscussClientAction } from "@mail/core/public_web/discuss_client_action";
import { WelcomePage } from "@mail/discuss/core/public/welcome_page";
import "@mail/discuss/core/public/discuss_client_action_patch";
import "@mail/discuss/call/public/discuss_client_action_patch";
import { onMounted, onWillUnmount } from "@odoo/owl";
import { effect } from "@web/core/utils/reactive";
import { browser } from "@web/core/browser/browser";
import { patch } from "@web/core/utils/patch";

const WAITING = "dental_waiting";

patch(WelcomePage.prototype, {
    setup() {
        super.setup(...arguments);
        onMounted(() => {
            if (this.store.discuss_public_thread?.defaultDisplayMode === WAITING) {
                this.enableMicrophone();
                this.enableVideo();
            }
        });
        onWillUnmount(() => {
            this.isClosed = true;
            this.stopTracksOnMediaStream(this.state.audioStream);
            this.stopTracksOnMediaStream(this.state.videoStream);
        });
    },
});

patch(DiscussClientAction.prototype, {
    setup() {
        super.setup(...arguments);
        // Hasta karşılama ekranındayken aramayı kabul ederse ekranı kapat.
        effect(
            (rtc) => {
                if (rtc.selfSession && this.publicState.welcome && this.isDentalWaitingRoom) {
                    this.publicState.welcome = false;
                    this.store.shouldDisplayWelcomeView = false;
                }
            },
            [this.rtc]
        );
    },
    get isDentalWaitingRoom() {
        return this.store.discuss_public_thread?.defaultDisplayMode === WAITING;
    },
    async restoreDiscussThread() {
        await super.restoreDiscussThread(...arguments);
        if (this.isDentalWaitingRoom && !this.dentalWelcomeShown) {
            this.dentalWelcomeShown = true;
            this.publicState.welcome = true;
            this.store.shouldDisplayWelcomeView = true;
        }
    },
    closeWelcomePage() {
        super.closeWelcomePage(...arguments);
        const thread = this.store.discuss_public_thread;
        // Hekim aramayı çoktan başlattıysa hasta doğrudan katılır.
        if (this.isDentalWaitingRoom && thread?.rtcSessions?.length && !this.rtc.selfSession) {
            const mute = browser.localStorage.getItem("discuss_call_preview_join_mute") === "true";
            const camera = browser.localStorage.getItem("discuss_call_preview_join_video") === "true";
            this.rtc.toggleCall(thread, { audio: !mute, camera });
        }
    },
});

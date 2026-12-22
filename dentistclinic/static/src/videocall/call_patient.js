/** Klinik: "Hastayı ara" — görüşme kanalını açar, aramayı başlatır, hasta sayfadaysa zil çalar. */
import { registry } from "@web/core/registry";
import { _t } from "@web/core/l10n/translation";

async function callPatient(env, action) {
    const params = action.params || {};
    const notification = env.services.notification;
    const store = env.services["mail.store"];
    const rtc = env.services["discuss.rtc"];
    const thread = await store.Thread.getOrFetch({ model: "discuss.channel", id: params.channel_id });
    if (!thread) {
        notification.add(_t("Görüşme kanalı açılamadı."), { type: "danger" });
        return;
    }
    thread.open();
    if (!thread.eq(rtc.state.channel)) {
        await rtc.toggleCall(thread, { camera: true });
    }
    const patient = params.patient || _t("Hasta");
    if (params.patient_online) {
        notification.add(_t("%s görüşme sayfasında; ekranı çalıyor.", patient), { type: "success" });
        return;
    }
    let message;
    if (params.notify_skipped) {
        message = _t("%s görüşme sayfasında değil. Çağrı az önce gönderildi; tekrar gönderilmedi.", patient);
    } else if (params.notified?.length) {
        message = _t("%(patient)s görüşme sayfasında değil. Bağlantı %(channels)s ile gönderildi; hasta açınca görüşmeye katılır.", {
            patient,
            channels: params.notified.join(", "),
        });
    } else {
        message = _t("%s görüşme sayfasında değil ve telefon/e-posta kaydı yok.", patient);
    }
    const buttons = params.wa_url
        ? [{
              name: _t("WhatsApp'tan gönder"),
              icon: "fa-whatsapp",
              primary: true,
              onClick: () => window.open(params.wa_url, "_blank", "noopener"),
          }]
        : [];
    notification.add(message, { type: "warning", sticky: true, buttons });
}

registry.category("actions").add("dentistclinic.call_patient", callPatient);

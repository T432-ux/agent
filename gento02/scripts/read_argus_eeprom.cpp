// Read official Argus device metadata only. No capture session is created.
#include <Argus/Argus.h>
#include <Argus/Ext/SensorEepromData.h>
#include <iomanip>
#include <iostream>
#include <vector>

int main() {
    Argus::UniqueObj<Argus::CameraProvider> provider(Argus::CameraProvider::create());
    auto *api = Argus::interface_cast<Argus::ICameraProvider>(provider);
    if (!api) return 1;
    std::vector<Argus::CameraDevice*> devices;
    if (api->getCameraDevices(&devices) != Argus::STATUS_OK) return 2;
    std::cout << "{\"capture_sessions_created\":0,\"devices\":[";
    for (std::size_t i=0; i<devices.size(); ++i) {
        if (i) std::cout << ',';
        auto *properties = Argus::interface_cast<Argus::ICameraProperties>(devices[i]);
        if (!properties) return 3;
        std::cout << "{\"argus_sensor_id\":" << i << ",\"placement\":\""
                  << properties->getSensorPlacement().getName() << "\"";
        auto *eeprom = Argus::interface_cast<Argus::Ext::ISensorEepromData>(devices[i]);
        if (!eeprom) {
            std::cout << ",\"eeprom_available\":false}";
            continue;
        }
        auto size = eeprom->getSensorEepromDataSize();
        if (!size || size>8192) return 4;
        std::vector<unsigned char> bytes(size);
        if (eeprom->getSensorEepromData(bytes.data(),size) != Argus::STATUS_OK) return 5;
        std::cout << ",\"eeprom_available\":true,\"bytes\":" << size << ",\"hex\":\"";
        for (auto b:bytes) std::cout << std::hex << std::setw(2) << std::setfill('0') << unsigned(b);
        std::cout << std::dec << "\"}";
    }
    std::cout << "]}" << std::endl;
    return 0;
}

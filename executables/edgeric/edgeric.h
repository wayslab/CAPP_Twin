#ifndef EDGERIC_H
#define EDGERIC_H

#include <fstream>
#include <iostream>
#include <map>
#include <mutex>
#include <tuple>
#include <zmq.hpp>
#include <optional>

// #include "metrics.pb.h"
#include "control_mcs.pb.h"
#include "control_weights.pb.h"
#include "metrics.pb.h"



class edgeric {

private:
    static std::map<uint16_t, float> weights_recved;
    static std::map<uint16_t, uint8_t> mcs_recved;

    static std::map<uint16_t, float> ue_cqis;
    static std::map<uint16_t, float> ue_snrs;
    static std::map<uint16_t, float> rx_bytes;
    static std::map<uint16_t, float> tx_bytes;
    static std::map<uint16_t, uint32_t> ue_ul_buffers;
    static std::map<uint16_t, uint32_t> ue_dl_buffers;
    static std::map<uint16_t, float> dl_tbs_ues;

    static uint32_t er_ran_index_weights;
    static uint32_t er_ran_index_mcs;
    static bool enable_logging;
    static bool initialized;
    static bool init_failed;
    /* guards all maps and the zmq sockets: setters run from MAC/UL-indication
     * context, send/recv from the per-slot scheduler hook */
    static std::mutex mtx;

    static void ensure_initialized(); // caller must hold mtx


public:
    
    static uint32_t tti_cnt;
    static void setTTI(uint32_t tti_count) {tti_cnt = tti_count;}
    static void printmyvariables();
    static void init();
    //Setters (mutex-guarded: may be called from a different thread than the
    //per-slot send/recv exchange)
    static void set_cqi(uint16_t rnti, float cqi) {std::lock_guard<std::mutex> g(mtx); ue_cqis[rnti] = cqi;}
    static void set_snr(uint16_t rnti, float snr) {std::lock_guard<std::mutex> g(mtx); ue_snrs[rnti] = snr;}
    static void set_ul_buffer(uint16_t rnti, uint32_t ul_buffer) {std::lock_guard<std::mutex> g(mtx); ue_ul_buffers[rnti] = ul_buffer;}
    static void set_dl_buffer(uint16_t rnti, uint32_t dl_buffer) {std::lock_guard<std::mutex> g(mtx); ue_dl_buffers[rnti] = dl_buffer;}
    static void set_tx_bytes(uint16_t rnti, float tbs) {std::lock_guard<std::mutex> g(mtx); tx_bytes[rnti] += tbs;}
    static void set_rx_bytes(uint16_t rnti, float tbs) {std::lock_guard<std::mutex> g(mtx); rx_bytes[rnti] += tbs;}
    static void set_dl_tbs(uint16_t rnti, float tbs) {std::lock_guard<std::mutex> g(mtx); dl_tbs_ues[rnti] = tbs;}
    static void shutdown();
    //////////////////////////////////// ZMQ function to send RT-E2 Report 
    static void send_to_er();
    
    //////////////////////////////////// ZMQ function to receive RT-E2 Policy - called at end of slot
    static void get_weights_from_er();
    static void get_mcs_from_er();

    //////////////////////////////////// Static getters - sets the control actions - called at slot beginning
    
    static std::optional<float> get_weights(uint16_t);
    static std::optional<uint8_t> get_mcs(uint16_t);
    


};


#endif // EDGERIC_H




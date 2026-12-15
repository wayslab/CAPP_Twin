/*
 * SPDX-License-Identifier: LicenseRef-CSSL-1.0
 */

#ifndef __RFSIMULATOR_H
#define __RFSIMULATOR_H
#include <stdbool.h>
void rxAddInput(c16_t **input_sig, cf_t *after_channel_sig, int rxAnt, channel_desc_t *channelDesc, int nbSamples);
void update_channel_model(channel_desc_t *channelDesc, int nbSamples, uint64_t TS);
/* TinyTwin: UL tap-file channel applied in the UE's tx path */
void txAddInput(const c16_t *input_sig, c16_t *after_channel_sig, channel_desc_t *channelDesc, int nbSamples);
#endif

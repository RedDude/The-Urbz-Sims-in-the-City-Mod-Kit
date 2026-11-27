/* Test mod (proof any-romance). A test writes `person` and `deals`; the next city tick runs the game's own
   social_pick_options that many times for that person, counts Flirt (0x43) and Kiss (0x45) among the three random
   choices, then (with save flag 10 on) adds 1 to a relationship of 0 and notes what it became. All put back. */
#include "game.h"
#include "mod.h"

#define social_pick_options GAME_FN(ADDR_social_pick_options, void (*)(void))
#define npc_sex             GAME_FN(ADDR_npc_sex, int (*)(int person))
#define add_relationship    GAME_FN(ADDR_add_relationship, int (*)(u32 base, int person, int delta))
#define REL_BASE            (ADDR_game_state + 0x14)     /* what social_add_rel passes */

/* 'RPRB' */
struct { u32 magic, person, deals, flirt, kiss, sex; s32 rel; u32 done; } romance_probe = { 0x42525052 };

void mod_on_tick(void)
{
    u32 n = romance_probe.deals;
    if (!n)
        return;
    int who = romance_probe.person;
    u8 *talk = (u8 *)ADDR_talk_partner, keep[0x18];
    memcpy(keep, talk, sizeof keep);
    *(u32 *)talk = who;
    u32 flirt = 0, kiss = 0;
    for (u32 i = 0; i < n; i++) {
        social_pick_options();
        for (int k = 0; k < 3; k++) {
            flirt += talk[0x10 + k] == 0x43;
            kiss += talk[0x10 + k] == 0x45;
        }
    }
    memcpy(talk, keep, sizeof keep);

    s8 *rel = (s8 *)(ADDR_relationships + (who - 31) * 4);
    u8 *flags = (u8 *)(REL_BASE + 0x101), had = *flags, old[4];
    memcpy(old, rel - 1, 4);
    *flags |= 4;                                        /* save flag 10 */
    *rel = 0;
    romance_probe.rel = add_relationship(REL_BASE, who, 1);
    memcpy(rel - 1, old, 4);
    *flags = had;

    romance_probe.sex = npc_sex(who);
    romance_probe.flirt = flirt;
    romance_probe.kiss = kiss;
    romance_probe.done++;
    romance_probe.deals = 0;
}

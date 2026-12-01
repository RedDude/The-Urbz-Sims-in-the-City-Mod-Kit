/* Bead List: the hidden Xizzle Beads, on the mod's page (Options > Mods > Bead List).

   A hidden Bead is an area record of type 26 (a search spot) whose byte +0x0E is 1 (docs/systems.md "Hidden
   Beads"). Every search spot has a number, 0-63, and when you search it the game sets that bit in
   spot_found_bits (two words, kept in its own save); a found spot is not made again. So the list needs no
   record of its own: it reads the game's. We only save which view is chosen.

   The page: "Beads found: found/all (page)" as its title, 4 places a page, the places you found. Two pictures: the Beads
   switch between "Found" and "All" (All: every place, the ones not found in grey; the goals' frame marks it),
   the map shows the next page. R / L change pages too. */
#include "game.h"
#include "mod.h"

#define found_bits ((const volatile u32 *)ADDR_spot_found_bits)

/* Every hidden Bead of the game: its search-spot number and what we call the place (at most about 150 px).
   Number 39 is one Bead in two places (The Crater and the Planet of Apes: the same spot number). */
static const struct { u8 spot; const char *place; } beads[] = {
    /* Miniopolis */
    { 36, "Urbania Park: bushes" },        /* by the small brownstone */
    { 30, "Urbania Park: bus tire" },      /* the school bus's back tire */
    { 48, "Hospital: plant" },
    { 43, "Pizza place: coat rack" },
    { 41, "University: big desk" },
    { 44, "Ball court: lowest vent" },
    { 34, "Coffee Shop: plant" },
    { 38, "Glasstown: trash can" },
    { 51, "Carnival: wagon" },
    /* Sim Quarter */
    { 28, "Museum: bushes" },
    { 46, "Riverboat: the ramp" },
    { 47, "Crawfish Shack: trash" },
    { 33, "Salty's room: bed" },
    { 22, "Cemetery: headstone" },
    /* The Bayou */
    { 18, "Bayou: tire, dark tree" },
    { 45, "Bayou: cemetery bushes" },
    { 29, "Bayou Bros: grill trees" },
    { 23, "Hayseed's Farm: flowers" },
    { 27, "Paradise Island: bush" },
    /* King Tower */
    { 50, "Water's Gym: lockers" },
    { 40, "Tower Lobby: plant" },
    { 37, "Secret Lab: by the cage" },
    /* Far away */
    { 42, "Magic Lamp: gold pots" },
    { 39, "Crater or Ape statue" },
    { 49, "Moon Base: rock" },
};
#define N_BEADS ((int)(sizeof beads / sizeof beads[0]))
#define PER_PAGE 4               /* a page with pictures has 4 lines */
#define ICON_BEADS 20            /* ui_sprite_table: the Collectibles screen's red Beads */
#define ICON_NEXT  223           /* ui_sprite_table: a treasure map (centred on its spot, unlike the arrows) */
#define ICON_Y     114

struct { u32 magic; u8 all, page, found, pages; } bead_list = { 0x44414542, 0, 0, 0, 0 };   /* 'BEAD' (tests) */

static int is_found(int spot)
{
    return (found_bits[spot >> 5] >> (spot & 31)) & 1;
}

static char *put(char *d, const char *s)
{
    while ((*d = *s++))
        d++;
    return d;
}

static char *put_num(char *d, int v)           /* 0-99 */
{
    int tens = 0;
    while (v >= 10) {
        v -= 10;
        tens++;
    }
    if (tens)
        *d++ = '0' + tens;
    *d++ = '0' + v;
    *d = 0;
    return d;
}

void mod_on_page(mod_page_t *p)
{
    int found = 0;
    for (int i = 0; i < N_BEADS; i++)
        found += is_found(beads[i].spot);

    int all = bead_list.all, page = bead_list.page, step = 0;
    if (p->tapped == 0) {                      /* the Beads picture: Found <-> All */
        all = !all;
        page = 0;
    }
    if (p->tapped == 1 || (p->keys_down & KEY_R))
        step = 1;
    else if (p->keys_down & KEY_L)
        step = -1;
    int listed = all ? N_BEADS : found;
    int pages = 1;
    while (pages * PER_PAGE < listed)
        pages++;
    page += step;
    if (page >= pages)
        page = step > 0 ? 0 : pages - 1;       /* round, both ways */
    if (page < 0)
        page = pages - 1;
    bead_list.all = all;
    bead_list.page = page;
    bead_list.found = found;
    bead_list.pages = pages;

    static char title[32];                     /* "Beads found: 25/25 (7/7)" */
    char *t = put(title, "Beads found: ");
    t = put_num(t, found);
    t = put(t, "/");
    t = put_num(t, N_BEADS);
    if (pages > 1) {
        t = put_num(put(t, " ("), page + 1);
        t = put_num(put(t, "/"), pages);
        put(t, ")");
    }
    p->title = title;

    if (!listed) {
        p->print(p, "None found yet.");
        p->print(p, "Tap the Beads to see all");
        p->print(p, "the hiding places.");
    }
    for (int i = 0, n = 0; i < N_BEADS; i++) {
        int got = is_found(beads[i].spot);
        if (!all && !got)
            continue;
        int k = n++ - page * PER_PAGE;
        if (k < 0 || k >= PER_PAGE)
            continue;
        p->dim = !got;
        p->print(p, beads[i].place);
    }
    p->dim = 0;

    p->selected = all ? 0 : -1;
    p->icon(p, ICON_BEADS, 40, ICON_Y, all ? "All" : "Found");
    if (pages > 1)                             /* (no spaces in picture labels: they came out garbled) */
        p->icon(p, ICON_NEXT, 100, ICON_Y, "Next");
}

int mod_on_save(u8 *buf, int max)
{
    if (max < 1)
        return -1;
    buf[0] = bead_list.all;
    return 1;
}

void mod_on_load(const u8 *buf, int len)
{
    bead_list.all = buf && len >= 1 && buf[0] == 1;
    bead_list.page = 0;
}

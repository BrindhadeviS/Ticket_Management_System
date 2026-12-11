import { Router } from "express";
import pool from "../../config/db.js";
import authMiddleware from "../../middleware/auth.middleware.js";
import roleMiddleware from "../../middleware/role.middleware.js";

const router = Router();

/**
 * Admin creates a new item.
 * Body: { name: string, sub_category_id: number, active?: boolean }
 */
router.post(
  "/",
  authMiddleware,
  roleMiddleware("Admin"),
  async (req, res) => {
    const { name, sub_category_id, active = true } = req.body;

    if (!sub_category_id || isNaN(Number(sub_category_id))) {
      return res.status(400).json({ success: false, message: "A valid sub_category_id is required." });
    }

    if (!name || typeof name !== "string" || !name.trim()) {
      return res.status(400).json({ success: false, message: "Item name is required." });
    }

    const trimmedName = name.trim();

    if (trimmedName.length < 2) {
      return res.status(400).json({ success: false, message: "Item name must be at least 2 characters long." });
    }

    if (trimmedName.length > 150) {
      return res.status(400).json({ success: false, message: "Item name cannot exceed 150 characters." });
    }

    try {
      const parentCheck = await pool.query(
        `SELECT sub_category_id, name FROM sub_categories WHERE sub_category_id = $1`,
        [sub_category_id]
      );
      if (parentCheck.rows.length === 0) {
        return res.status(404).json({ success: false, message: "Parent sub-category not found." });
      }

      const existing = await pool.query(
        `SELECT item_id FROM items WHERE sub_category_id = $1 AND LOWER(TRIM(name)) = LOWER($2)`,
        [sub_category_id, trimmedName]
      );

      if (existing.rows.length > 0) {
        return res.status(409).json({
          success: false,
          message: `Item "${trimmedName}" already exists under "${parentCheck.rows[0].name}".`,
        });
      }

      const result = await pool.query(
        `INSERT INTO items (name, sub_category_id, active) VALUES ($1, $2, $3) RETURNING *`,
        [trimmedName, sub_category_id, active]
      );
      res.status(201).json({ success: true, data: result.rows[0] });
    } catch (err) {
      console.error(err);
      if (err.code === "23505") {
        return res.status(409).json({ success: false, message: `Item "${trimmedName}" already exists in this sub-category.` });
      }
      if (err.code === "23503") {
        return res.status(404).json({ success: false, message: "Parent sub-category not found." });
      }
      res.status(500).json({ success: false, message: "Failed to create item" });
    }
  }
);

router.get("/", async (req, res) => {
  const { sub_category_id, include_inactive } = req.query;
  const includeInactive = include_inactive === "true";

  try {
    const conditions = [];
    const params = [];

    if (sub_category_id) {
      params.push(Number(sub_category_id));
      conditions.push(`i.sub_category_id = $${params.length}`);
    }
    if (!includeInactive) {
      conditions.push(`i.active = true`);
    }

    const whereClause = conditions.length > 0 ? `WHERE ${conditions.join(" AND ")}` : "";

    if (includeInactive) {
      const result = await pool.query(
        `SELECT i.*,
                s.name AS sub_category_name,
                s.category_id,
                c.name AS category_name,
                (
                  SELECT COUNT(*)::int
                  FROM tickets t
                  WHERE LOWER(TRIM(t.category)) = LOWER(TRIM(c.name))
                    AND LOWER(TRIM(t.sub_category)) = LOWER(TRIM(s.name))
                    AND LOWER(TRIM(t.item)) = LOWER(TRIM(i.name))
                ) AS ticket_count
         FROM items i
         JOIN sub_categories s ON s.sub_category_id = i.sub_category_id
         JOIN categories c ON c.category_id = s.category_id
         ${whereClause}
         ORDER BY i.sort_order ASC, i.name ASC`,
        params
      );
      return res.json({ success: true, data: result.rows });
    }

    const result = await pool.query(
      `SELECT i.* FROM items i
       ${whereClause}
       ORDER BY i.sort_order ASC, i.name ASC`,
      params
    );
    res.json({ success: true, data: result.rows });
  } catch (err) {
    console.error(err);
    res.status(500).json({ success: false, message: "Failed to fetch items" });
  }
});

/**
 * PUT /api/items/:id
 * Admin updates item name (cascading to tickets.item) and/or active status.
 */
router.put(
  "/:id",
  authMiddleware,
  roleMiddleware("Admin"),
  async (req, res) => {
    const itemId = Number(req.params.id);
    if (isNaN(itemId)) {
      return res.status(400).json({ success: false, message: "Invalid item ID." });
    }

    const { name, active, sub_category_id } = req.body || {};
    const client = await pool.connect();

    try {
      await client.query("BEGIN");

      const currentRes = await client.query(
        `SELECT i.*, s.name AS sub_category_name, c.name AS category_name
         FROM items i
         JOIN sub_categories s ON s.sub_category_id = i.sub_category_id
         JOIN categories c ON c.category_id = s.category_id
         WHERE i.item_id = $1 FOR UPDATE OF i`,
        [itemId]
      );
      if (currentRes.rows.length === 0) {
        await client.query("ROLLBACK");
        return res.status(404).json({ success: false, message: "Item not found." });
      }

      const current = currentRes.rows[0];
      let nextName = current.name;
      let nextActive = current.active;
      let nextSubId = current.sub_category_id;
      let nextSubName = current.sub_category_name;
      let nextCatName = current.category_name;

      if (sub_category_id !== undefined && Number(sub_category_id) !== Number(current.sub_category_id)) {
        const targetSubId = Number(sub_category_id);
        if (isNaN(targetSubId)) {
          await client.query("ROLLBACK");
          return res.status(400).json({ success: false, message: "Invalid target sub_category_id." });
        }
        const targetSubRes = await client.query(
          `SELECT s.sub_category_id, s.name AS sub_category_name, c.name AS category_name
           FROM sub_categories s
           JOIN categories c ON c.category_id = s.category_id
           WHERE s.sub_category_id = $1`,
          [targetSubId]
        );
        if (targetSubRes.rows.length === 0) {
          await client.query("ROLLBACK");
          return res.status(404).json({ success: false, message: "Target parent sub-category not found." });
        }
        nextSubId = targetSubId;
        nextSubName = targetSubRes.rows[0].sub_category_name;
        nextCatName = targetSubRes.rows[0].category_name;
      }

      if (name !== undefined) {
        if (typeof name !== "string" || !name.trim()) {
          await client.query("ROLLBACK");
          return res.status(400).json({ success: false, message: "Item name is required." });
        }
        const trimmed = name.trim();
        if (trimmed.length < 2) {
          await client.query("ROLLBACK");
          return res.status(400).json({ success: false, message: "Item name must be at least 2 characters long." });
        }
        if (trimmed.length > 150) {
          await client.query("ROLLBACK");
          return res.status(400).json({ success: false, message: "Item name cannot exceed 150 characters." });
        }
        nextName = trimmed;
      }

      const dup = await client.query(
        `SELECT item_id FROM items
         WHERE sub_category_id = $1 AND LOWER(TRIM(name)) = LOWER($2) AND item_id <> $3`,
        [nextSubId, nextName, itemId]
      );
      if (dup.rows.length > 0) {
        await client.query("ROLLBACK");
        return res.status(409).json({
          success: false,
          message: `Item "${nextName}" already exists under "${nextSubName}".`,
        });
      }

      if (active !== undefined) {
        nextActive = Boolean(active);
      }

      const updated = await client.query(
        `UPDATE items SET name = $1, active = $2, sub_category_id = $3 WHERE item_id = $4 RETURNING *`,
        [nextName, nextActive, nextSubId, itemId]
      );

      if (
        nextName !== current.name ||
        nextSubName !== current.sub_category_name ||
        nextCatName !== current.category_name
      ) {
        await client.query(
          `UPDATE tickets
           SET category = $1, sub_category = $2, item = $3
           WHERE LOWER(TRIM(category)) = LOWER(TRIM($4))
             AND LOWER(TRIM(sub_category)) = LOWER(TRIM($5))
             AND LOWER(TRIM(item)) = LOWER(TRIM($6))`,
          [nextCatName, nextSubName, nextName, current.category_name, current.sub_category_name, current.name]
        );
      }

      await client.query("COMMIT");
      res.json({ success: true, data: updated.rows[0] });
    } catch (err) {
      await client.query("ROLLBACK");
      console.error("Update item error:", err);
      res.status(500).json({ success: false, message: "Failed to update item." });
    } finally {
      client.release();
    }
  }
);

/**
 * DELETE /api/items/:id
 * Admin deletes an item. Existing tickets keep their text values.
 */
router.delete(
  "/:id",
  authMiddleware,
  roleMiddleware("Admin"),
  async (req, res) => {
    const itemId = Number(req.params.id);
    if (isNaN(itemId)) {
      return res.status(400).json({ success: false, message: "Invalid item ID." });
    }

    try {
      const deleted = await pool.query(
        `DELETE FROM items WHERE item_id = $1 RETURNING *`,
        [itemId]
      );
      if (deleted.rows.length === 0) {
        return res.status(404).json({ success: false, message: "Item not found." });
      }
      res.json({ success: true, message: "Item deleted.", data: deleted.rows[0] });
    } catch (err) {
      console.error("Delete item error:", err);
      res.status(500).json({ success: false, message: "Failed to delete item." });
    }
  }
);

export default router;

"use client";

export type ProfileFieldsValue = {
  diet: string;
  allergens: string;
  city: string;
  budget: string;
};

const cities = ["Bengaluru", "Chennai", "Delhi", "Hyderabad", "Mumbai", "Pune"];

type Props = {
  value: ProfileFieldsValue;
  onChange: (value: ProfileFieldsValue) => void;
};

export function ProfileFields({ value, onChange }: Props) {
  function update(field: keyof ProfileFieldsValue, nextValue: string) {
    onChange({ ...value, [field]: nextValue });
  }

  return (
    <div className="profile-fields">
      <label className="form-field">
        <span>Diet preference</span>
        <select
          autoComplete="off"
          value={value.diet}
          onChange={(event) => update("diet", event.target.value)}
        >
          <option value="veg">Vegetarian</option>
          <option value="jain">Jain</option>
          <option value="eggetarian">Eggetarian</option>
          <option value="nonveg">Non-vegetarian</option>
        </select>
      </label>

      <label className="form-field">
        <span>City</span>
        <select
          autoComplete="address-level2"
          value={value.city}
          onChange={(event) => update("city", event.target.value)}
        >
          {cities.map((city) => (
            <option key={city} value={city}>
              {city}
            </option>
          ))}
        </select>
      </label>

      <label className="form-field">
        <span>Allergens</span>
        <input
          autoComplete="off"
          maxLength={300}
          placeholder="e.g. peanuts, dairy"
          value={value.allergens}
          onChange={(event) => update("allergens", event.target.value)}
        />
        <small>Separate items with commas. We validate supported allergens.</small>
      </label>

      <label className="form-field">
        <span>Budget (₹)</span>
        <input
          inputMode="decimal"
          max="1000000"
          min="1"
          required
          step="0.01"
          type="number"
          value={value.budget}
          onChange={(event) => update("budget", event.target.value)}
        />
      </label>
    </div>
  );
}

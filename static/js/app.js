// Client-side helpers for the E-Voting website.

// Ask for confirmation before a vote is cast (cannot be undone).
function confirmVote(form) {
  var selected = form.querySelector("input[name='candidate_id']:checked");
  if (!selected) {
    alert("Please select a candidate first.");
    return false;
  }
  var name = selected.closest(".candidate-card")
    .querySelector(".c-name").textContent.trim();
  return confirm(
    "Cast your vote for \"" + name + "\"?\n\n" +
    "This action cannot be undone.");
}

// Auto-format the CNIC input (54401-5555555-5) while typing.
document.addEventListener("DOMContentLoaded", function () {
  var cnicInput = document.getElementById("cnic");
  if (cnicInput) {
    cnicInput.addEventListener("input", function () {
      var digits = this.value.replace(/\D/g, "").slice(0, 13);
      var out = digits;
      if (digits.length > 5) out = digits.slice(0, 5) + "-" + digits.slice(5);
      if (digits.length > 12) {
        out = digits.slice(0, 5) + "-" + digits.slice(5, 12) + "-" + digits.slice(12);
      }
      this.value = out;
    });
  }
});

// Client-side helpers for the E-Voting website (demo prototype).

// Basic CNIC format check before submitting the register form.
function validateRegister(form) {
  var cnic = form.cnic.value.trim();
  var pattern = /^\d{5}-\d{7}-\d$/;
  if (!pattern.test(cnic)) {
    alert("Please enter the CNIC in the format 42101-1234567-1 (13 digits).");
    form.cnic.focus();
    return false;
  }
  if (form.password.value.length < 6) {
    alert("Password must be at least 6 characters.");
    return false;
  }
  if (form.password.value !== form.confirm.value) {
    alert("Passwords do not match.");
    return false;
  }
  return true;
}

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
    "This cannot be changed. One vote per ballot type.");
}

// Auto-format CNIC input as 42101-1234567-1 while typing.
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
